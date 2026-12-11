import hashlib, secrets, uuid
from datetime import datetime, timedelta, timezone
import psycopg
from pwdlib import PasswordHash
from database import get_pool, sql
from config import ADMIN_USERNAME, ADMIN_PASSWORD_HASH, SESSION_EXPIRE_HOURS

ph = PasswordHash.recommended()

class UserError(Exception):
    """Message is safe to show to the tutor."""

def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()

def _now():
    return datetime.now(timezone.utc)

# ---------- tutors ----------
def register(username, password, code):
    username = username.strip()
    if not username or len(username) > 50:
        raise UserError("Username must be 1-50 characters.")
    if not 12 <= len(password) <= 128:
        raise UserError("Password must be 12-128 characters.")
    hashed = ph.hash(password)
    try:
        with get_pool().connection() as conn:          # one transaction
            used = conn.execute(
                """UPDATE invitation_codes SET used_at=%s
                   WHERE code_hash=%s AND used_at IS NULL AND expires_at > %s
                   RETURNING code_hash""",
                (_now(), _h(code.strip()), _now())).fetchone()
            if not used:
                raise UserError("Invitation code is invalid, already used or expired.")
            conn.execute(
                "INSERT INTO tutors (tutor_id, username, password_hash) VALUES (%s,%s,%s)",
                (str(uuid.uuid4()), username, hashed))
    except psycopg.errors.UniqueViolation:
        raise UserError("This username is already registered.")   # code use rolled back

def cleanup_expired():
    sql("DELETE FROM sessions WHERE expires_at <= %s", (_now(),))

def login(username, password):
    rows = sql("SELECT tutor_id, password_hash FROM tutors WHERE username=%s AND is_active",
               (username.strip(),))
    if not rows or not ph.verify(password, rows[0][1]):
        raise UserError("Invalid username or password.")
    tutor_id = rows[0][0]
    cleanup_expired()
    token, sid = secrets.token_urlsafe(32), str(uuid.uuid4())
    with get_pool().connection() as conn:
        # Ends any other tab's session AND (via CASCADE) deletes its schemes/statistics.
        conn.execute("DELETE FROM sessions WHERE tutor_id=%s", (tutor_id,))
        conn.execute(
            "INSERT INTO sessions (session_id, token_hash, tutor_id, created_at, expires_at) "
            "VALUES (%s,%s,%s,%s,%s)",
            (sid, _h(token), tutor_id, _now(), _now() + timedelta(hours=SESSION_EXPIRE_HOURS)))
    return {"token": token, "session_id": sid, "tutor_id": tutor_id, "username": username.strip()}

def check_session(token):
    if not token:
        return None
    if secrets.randbelow(20) == 0:
        cleanup_expired()
    rows = sql(
        """UPDATE sessions s SET expires_at=%s
           FROM tutors t
           WHERE t.tutor_id = s.tutor_id AND s.token_hash=%s AND t.is_active AND s.expires_at > %s
           RETURNING s.session_id, s.tutor_id, t.username""",
        (_now() + timedelta(hours=SESSION_EXPIRE_HOURS), _h(token), _now()))
    return dict(zip(("session_id", "tutor_id", "username"), rows[0])) if rows else None

def logout(session_id):
    sql("DELETE FROM sessions WHERE session_id=%s", (session_id,))   # cascades

# ---------- admin ----------
def admin_login(username, password):
    if not ADMIN_PASSWORD_HASH:
        raise UserError("Administrator password is not configured in secrets.")
    ok = secrets.compare_digest(username.encode(), str(ADMIN_USERNAME).encode())
    try:
        ok = ph.verify(password, ADMIN_PASSWORD_HASH) and ok
    except Exception:
        ok = False
    if not ok:
        raise UserError("Invalid administrator credentials.")

def generate_invitation():
    code, exp = secrets.token_urlsafe(16), _now() + timedelta(days=7)
    sql("INSERT INTO invitation_codes (code_hash, created_at, expires_at, used_at) "
        "VALUES (%s,%s,%s,NULL)", (_h(code), _now(), exp))
    return code, exp

def list_tutors():
    rows = sql("SELECT tutor_id, username, is_active, created_at FROM tutors ORDER BY created_at DESC")
    return [dict(tutor_id=r[0], username=r[1], is_active=r[2], created_at=r[3]) for r in rows]

def set_tutor_active(tutor_id, active: bool):
    with get_pool().connection() as conn:
        n = conn.execute("UPDATE tutors SET is_active=%s WHERE tutor_id=%s",
                         (active, tutor_id)).rowcount
        if not n:
            raise UserError("Tutor not found.")
        if not active:
            conn.execute("DELETE FROM sessions WHERE tutor_id=%s", (tutor_id,))