"""Email for attendance verification: sends codes and verifications, reads STOP
replies, and deletes its own sent copies so no addresses pile up in the mailbox.

Works with any mailbox that allows IMAP and SMTP with a password (a Gmail app
password, StackMail, and so on). Settings: [email] in config.toml; the password
in .env as VOA_EMAIL_PASSWORD. Runs in background threads so a slow mail server
never holds up the meeting.

Nothing here keeps addresses: each message is sent, its sent copy is deleted,
and it's forgotten.
"""
from __future__ import annotations

import email.utils
import imaplib
import queue
import re
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage

GMAIL_SENT = '"[Gmail]/Sent Mail"'
GMAIL_TRASH = '"[Gmail]/Trash"'


class Mailer:
    def __init__(self, cfg: dict, env: dict, log=print, on_stop=None):
        e = cfg.get("email", {})
        self.user = e.get("username", "")
        self.password = env.get("VOA_EMAIL_PASSWORD", "")
        self.smtp_host = e.get("smtp_host", "smtp.gmail.com")
        self.smtp_port = int(e.get("smtp_port", 465))
        self.imap_host = e.get("imap_host", "imap.gmail.com")
        self.from_name = e.get("from_name", "Attendance confirmation")
        self.sent_folder = e.get("sent_folder", GMAIL_SENT if "gmail" in self.smtp_host else '"Sent"')
        self.trash_folder = e.get("trash_folder", GMAIL_TRASH if "gmail" in self.smtp_host else "")
        self.log = log
        self.on_stop = on_stop or (lambda addr: None)   # called with each address that replied STOP
        self.out: queue.Queue = queue.Queue()
        self.sent_ids: list[str] = []
        self.lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return bool(self.user and self.password)

    def start(self):
        if not self.ready:
            return
        threading.Thread(target=self._sender, daemon=True, name="mail-out").start()
        threading.Thread(target=self._housekeeping, daemon=True, name="mail-in").start()

    def send(self, to: str, subject: str, body: str):
        self.out.put((to, subject, body))

    def _sender(self):
        while True:
            to, subject, body = self.out.get()
            msg = EmailMessage()
            msg["From"] = email.utils.formataddr((self.from_name, self.user))
            msg["To"] = to
            msg["Subject"] = subject
            msg["Message-ID"] = email.utils.make_msgid(domain="safety-helper.invalid")
            msg.set_content(body)
            for attempt in range(3):
                try:
                    if self.smtp_port == 465:
                        with smtplib.SMTP_SSL(self.smtp_host, 465, context=ssl.create_default_context(), timeout=30) as s:
                            s.login(self.user, self.password)
                            s.send_message(msg)
                    else:
                        with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=30) as s:
                            s.starttls(context=ssl.create_default_context())
                            s.login(self.user, self.password)
                            s.send_message(msg)
                    with self.lock:
                        self.sent_ids.append(msg["Message-ID"])
                    self.log("email sent")
                    break
                except Exception as e:
                    self.log(f"FAILED to send an email (try {attempt + 1}): {type(e).__name__}")
                    time.sleep(10 * (attempt + 1))

    def _housekeeping(self):
        """Every 2 minutes: delete sent copies, and read STOP replies (then delete them)."""
        while True:
            time.sleep(120)
            try:
                self._clean_once()
            except Exception as e:
                self.log(f"FAILED mailbox housekeeping: {type(e).__name__}")

    CODE_SUBJECT = "Your confirmation code"

    def _clean_once(self):
        """Only touches what the helper itself made: its sent copies, and replies to its
        code emails. Everything else in the mailbox is left alone."""
        with self.lock:
            ids, self.sent_ids = self.sent_ids, []
        trash_ids: list[str] = []
        with imaplib.IMAP4_SSL(self.imap_host, 993, ssl_context=ssl.create_default_context()) as m:
            m.login(self.user, self.password)
            # 1. our own sent copies, found by the Message-ID we gave them
            if ids and m.select(self.sent_folder)[0] == "OK":
                for mid in ids:
                    for num in self._search(m, "HEADER", "Message-ID", mid):
                        self._delete(m, num)
                    trash_ids.append(mid)
                m.expunge()
            # 2. replies to code emails: STOP blocks the address; then the reply is deleted
            if m.select("INBOX")[0] == "OK":
                for num in self._search(m, "SUBJECT", self.CODE_SUBJECT):
                    typ, parts = m.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM MESSAGE-ID)] BODY.PEEK[TEXT]<0.500>)")
                    chunks = [p[1].decode(errors="replace") for p in parts if isinstance(p, tuple)]
                    head = chunks[0] if chunks else ""
                    body = chunks[1] if len(chunks) > 1 else ""
                    frm = re.search(r"^From:(.*)$", head, re.I | re.M)
                    sender = email.utils.parseaddr(frm.group(1))[1] if frm else ""
                    mid = re.search(r"^Message-ID:\s*(\S+)", head, re.I | re.M)
                    if sender and re.search(r"(^|\s)stop\b", body.strip()[:200], re.I):
                        self.on_stop(sender)
                        self.log("STOP reply: address blocked")
                    self._delete(m, num)
                    if mid:
                        trash_ids.append(mid.group(1))
                m.expunge()
            # 3. empty those same messages out of the Gmail trash, and nothing else
            if self.trash_folder and trash_ids and m.select(self.trash_folder)[0] == "OK":
                for mid in trash_ids:
                    for num in self._search(m, "HEADER", "Message-ID", mid):
                        m.store(num, "+FLAGS", "\\Deleted")
                m.expunge()

    @staticmethod
    def _search(m, *criteria) -> list:
        typ, data = m.search(None, *criteria)
        return data[0].split() if typ == "OK" and data and data[0] else []

    def _delete(self, m, num):
        if self.trash_folder:
            m.copy(num, self.trash_folder)
        m.store(num, "+FLAGS", "\\Deleted")
