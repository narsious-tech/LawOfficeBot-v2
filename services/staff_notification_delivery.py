"""Private staff delivery with durable, free-window WhatsApp catch-up."""
import hashlib
import logging
import re
import html
import psycopg2
from psycopg2.extras import RealDictCursor
from config import DATABASE_URL

logger = logging.getLogger(__name__)


def plain_text(text):
    return html.unescape(re.sub(r'</?(?:b|i|code|pre)>', '', text))


def staff_recipients(names=None):
    conn = psycopg2.connect(DATABASE_URL, connect_timeout=15)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('SELECT telegram_user_id,staff_name,whatsapp_phone FROM staff_accounts WHERE COALESCE(is_active,TRUE)=TRUE')
            rows = [dict(row) for row in cur.fetchall()]
        wanted = {name.strip().casefold() for name in names} if names is not None else None
        return [row for row in rows if wanted is None or str(row['staff_name']).strip().casefold() in wanted]
    finally:
        conn.close()


def _schema(cur):
    cur.execute('''CREATE TABLE IF NOT EXISTS whatsapp_staff_notification_queue (
        id BIGSERIAL PRIMARY KEY, phone TEXT NOT NULL, event_key TEXT NOT NULL,
        body TEXT NOT NULL, next_chunk INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        expires_at TIMESTAMPTZ NOT NULL, sent_at TIMESTAMPTZ,
        UNIQUE(phone,event_key))''')


def flush_staff_notifications(phone):
    from services.whatsapp_cloud import normalize_phone, send_text_message
    from services.whatsapp_morning_delivery_service import split_whatsapp_message
    phone = normalize_phone(phone)
    conn = psycopg2.connect(DATABASE_URL, connect_timeout=15)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            _schema(cur)
            conn.commit()
            cur.execute("SELECT 1 FROM whatsapp_inbound_messages WHERE sender_phone=%s AND received_at>=NOW()-INTERVAL '24 hours' LIMIT 1", (phone,))
            if not cur.fetchone():
                return 'QUEUED'
            cur.execute('SELECT id FROM whatsapp_staff_notification_queue WHERE phone=%s AND sent_at IS NULL AND expires_at>NOW() ORDER BY id LIMIT 10', (phone,))
            ids = [row['id'] for row in cur.fetchall()]
            for row_id in ids:
                # Session lock spans progress commits, excluding concurrent webhook deliveries.
                cur.execute('SELECT pg_try_advisory_lock(%s) AS locked', (row_id,))
                if not cur.fetchone()['locked']:
                    continue
                try:
                    cur.execute('SELECT * FROM whatsapp_staff_notification_queue WHERE id=%s AND sent_at IS NULL AND expires_at>NOW()', (row_id,))
                    row = cur.fetchone()
                    if not row:
                        continue
                    chunks = split_whatsapp_message(row['body'])
                    for index in range(row['next_chunk'], len(chunks)):
                        send_text_message(phone, chunks[index])
                        cur.execute('UPDATE whatsapp_staff_notification_queue SET next_chunk=%s WHERE id=%s', (index + 1, row_id))
                        conn.commit()
                    cur.execute('UPDATE whatsapp_staff_notification_queue SET sent_at=NOW() WHERE id=%s', (row_id,))
                    conn.commit()
                finally:
                    conn.rollback()
                    cur.execute('SELECT pg_advisory_unlock(%s)', (row_id,))
                    conn.commit()
            return 'SENT'
    finally:
        conn.close()


def _recipient_groups(rows):
    groups = {}
    for row in rows:
        name = str(row.get('staff_name') or '').strip()
        if name:
            groups.setdefault(name.casefold(), []).append((name, row.get('whatsapp_phone')))
    return groups.values()


def _event_status(conn, phone, stored_key):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT sent_at IS NOT NULL, expires_at <= NOW()
               FROM whatsapp_staff_notification_queue WHERE phone=%s AND event_key=%s""",
            (phone, stored_key),
        )
        row = cur.fetchone()
    if row and row[0]:
        return 'sent'
    return 'queued' if row and not row[1] else 'failed'


def deliver_staff_whatsapp(text, event_key, names=None, expires_at=None):
    from services.whatsapp_cloud import normalize_phone
    result = {'sent': [], 'queued': [], 'missing': [], 'failed': []}
    stored_key = hashlib.sha256(str(event_key).encode()).hexdigest()
    body = plain_text(text)
    processed = {}
    for profiles in _recipient_groups(staff_recipients(names)):
        name = profiles[0][0]
        raw_phones = {phone for _, phone in profiles if phone and str(phone).strip()}
        if not raw_phones:
            result['missing'].append(name)
            continue
        phones = set()
        for raw in raw_phones:
            try:
                phones.add(normalize_phone(raw))
            except ValueError:
                logger.warning('Ignoring an invalid staff WhatsApp link for %s', name)
        if len(phones) != 1:
            # Two different valid links for one name cannot be resolved safely here.
            result['failed'].append(name)
            continue
        phone = phones.pop()
        if phone in processed:
            result[processed[phone]].append(name)
            continue
        status = 'failed'
        conn = None
        try:
            conn = psycopg2.connect(DATABASE_URL, connect_timeout=15)
            with conn.cursor() as cur:
                _schema(cur)
                cur.execute("""INSERT INTO whatsapp_staff_notification_queue(phone,event_key,body,expires_at)
                    VALUES (%s,%s,%s,COALESCE(%s::timestamptz,NOW()+INTERVAL '3 days'))
                    ON CONFLICT(phone,event_key) DO NOTHING""", (phone, stored_key, body, expires_at))
            conn.commit()
            status = _event_status(conn, phone, stored_key)
            conn.commit()
            if status == 'queued':
                # The generic flush result describes the phone, not this event.
                status = 'failed'
                flush_staff_notifications(phone)
                status = _event_status(conn, phone, stored_key)
        except Exception:
            logger.exception('Staff WhatsApp delivery failed for %s', name)
        finally:
            if conn:
                conn.close()
        processed[phone] = status
        result[status].append(name)
    return result


def staff_whatsapp_status_lines(result):
    labels = (
        ('sent', 'WhatsApp submitted'),
        ('queued', 'WhatsApp queued (may require another message to the bot)'),
        ('missing', 'WhatsApp not linked'),
        ('failed', 'WhatsApp failed or conflicting link'),
    )
    return [f"{label}: {', '.join(result[key])}" for key, label in labels if result[key]] or [
        'WhatsApp: no eligible staff recipients.'
    ]


def file_event_key(target, text):
    return 'files:' + str(target) + ':' + hashlib.sha256(plain_text(text).encode()).hexdigest()


async def notify_ecourts_staff(context, text, event_key):
    import asyncio
    names = ('Priya', 'Preet')
    try:
        recipients = await asyncio.to_thread(staff_recipients, names)
        for staff in recipients:
            try:
                if staff.get('telegram_user_id'):
                    for start in range(0, len(plain_text(text)), 3900):
                        await context.bot.send_message(chat_id=int(staff['telegram_user_id']), text=plain_text(text)[start:start+3900])
                    if str(staff['staff_name']).strip().casefold() == 'priya':
                        await context.bot.send_message(chat_id=int(staff['telegram_user_id']), text="Review dates with /ecourtsdatecheck in Telegram or send DATES on WhatsApp.")
            except Exception:
                logger.exception('Private eCourts Telegram delivery failed for %s', staff['staff_name'])
        result = await asyncio.to_thread(deliver_staff_whatsapp, text, event_key, names)
        logger.info('eCourts staff WhatsApp delivery: %s', result)
    except Exception:
        logger.exception('eCourts staff notifications failed; sync result is preserved')
