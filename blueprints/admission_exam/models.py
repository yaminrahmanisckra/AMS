"""Admission Exam models: self-contained module for masters admission cycles.

No coupling with the rest of the app except User (for committee access control
and payment-verification audit fields).
"""
from datetime import datetime
from extensions import db
from werkzeug.security import generate_password_hash, check_password_hash
from utils.timezone import bd_now_naive as _bd_now_naive, format_bd


class AdmissionCycle(db.Model):
    """One admission exam run (e.g. 'LLM Admission 2026'). Has a unique public link."""
    __tablename__ = 'admission_cycle'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    public_token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default='draft')  # draft / open / closed
    # Master switch: when False, public apply link is unavailable (admin can still manage).
    is_enabled = db.Column(db.Boolean, nullable=False, default=True)
    fee_amount = db.Column(db.String(20), nullable=True)
    rocket_account_number = db.Column(db.String(50), nullable=True)
    bkash_account_number = db.Column(db.String(50), nullable=True)
    nagad_account_number = db.Column(db.String(50), nullable=True)
    # Comma-separated method keys — which payment options applicants may use.
    payment_methods_enabled = db.Column(db.String(120), nullable=False, default='agrani_bank')
    agrani_account_number = db.Column(db.String(80), nullable=True)
    agrani_account_name = db.Column(db.String(120), nullable=True)
    agrani_routing_number = db.Column(db.String(40), nullable=True)
    agrani_branch = db.Column(db.String(120), nullable=True)
    apply_start = db.Column(db.DateTime, nullable=True)
    apply_end = db.Column(db.DateTime, nullable=True)
    app_id_prefix = db.Column(db.String(20), nullable=False, default='APP')
    roll_prefix = db.Column(db.String(20), nullable=False, default='')
    roll_start = db.Column(db.Integer, nullable=False, default=1)
    # Zero-pad numeric part: 0/1 = none, 2 = 01, 3 = 001, 4 = 0001, …
    roll_pad_width = db.Column(db.Integer, nullable=False, default=0)
    admit_published = db.Column(db.Boolean, nullable=False, default=False)
    # Public result lists on the admission portal (+ downloadable PDF).
    eligible_list_published = db.Column(db.Boolean, nullable=False, default=False)
    selected_list_published = db.Column(db.Boolean, nullable=False, default=False)
    instructions = db.Column(db.Text, nullable=True)
    # JSON list of field defs (form / admit card / application PDF). See fields.py.
    field_schema = db.Column(db.Text, nullable=True)
    # JSON list of suggested document tags for certificate/transcript uploads.
    document_tags = db.Column(db.Text, nullable=True)
    # When False, applicants cannot upload academic certificates / transcripts.
    documents_enabled = db.Column(db.Boolean, nullable=False, default=True)
    # Application form declaration text (customizable; NULL = use default).
    declaration_text = db.Column(db.Text, nullable=True)
    exam_date = db.Column(db.String(120), nullable=True)   # shown on admit card
    exam_venue = db.Column(db.String(200), nullable=True)  # shown on admit card
    chairman_signature_path = db.Column(db.String(255), nullable=True)  # image for admit card
    # QR-coded answer scripts: marks are entered by code; rolls stay hidden
    # until the chairman reveals them.
    coding_enabled = db.Column(db.Boolean, nullable=False, default=False)
    # Roll bubbles (OMR) on Part 1 of the covers, read by the phone camera.
    coding_omr_enabled = db.Column(db.Boolean, nullable=False, default=False)
    rolls_revealed_at = db.Column(db.DateTime, nullable=True)
    rolls_revealed_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    committee_members = db.relationship(
        'AdmissionCommitteeMember', backref='cycle', lazy='dynamic',
        cascade='all, delete-orphan'
    )
    candidates = db.relationship(
        'AdmissionCandidate', backref='cycle', lazy='dynamic',
        cascade='all, delete-orphan'
    )
    waiting_lists = db.relationship(
        'AdmissionWaitingList', backref='cycle', lazy='dynamic',
        cascade='all, delete-orphan',
        order_by='AdmissionWaitingList.sort_order, AdmissionWaitingList.id',
    )

    @property
    def is_cycle_enabled(self):
        """False when admin has disabled the whole cycle (public link blocked)."""
        val = getattr(self, 'is_enabled', True)
        if isinstance(val, str):
            return val.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(val)

    @property
    def is_documents_enabled(self):
        """False when admin has turned off certificate/transcript uploads."""
        val = getattr(self, 'documents_enabled', True)
        if val is None:
            return True
        if isinstance(val, str):
            return val.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(val)

    @staticmethod
    def _flag_true(val, default=False):
        if val is None:
            return default
        if isinstance(val, str):
            return val.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(val)

    @property
    def is_eligible_list_published(self):
        return self._flag_true(getattr(self, 'eligible_list_published', False))

    @property
    def is_selected_list_published(self):
        return self._flag_true(getattr(self, 'selected_list_published', False))

    @property
    def is_application_open(self):
        """Applications accepted only when enabled, status open, and within the window (if set)."""
        if not self.is_cycle_enabled:
            return False
        return self.application_closed_reason is None

    def enabled_payment_methods(self):
        """Ordered list of payment method keys enabled for this cycle."""
        from blueprints.admission_exam.fields import (
            ALL_PAYMENT_METHODS, DEFAULT_PAYMENT_METHOD, PAYMENT_METHOD_ORDER,
        )
        allowed = ALL_PAYMENT_METHODS
        raw = (self.payment_methods_enabled or DEFAULT_PAYMENT_METHOD).strip().lower()
        methods = []
        for part in raw.replace(';', ',').split(','):
            key = part.strip()
            if key in allowed and key not in methods:
                methods.append(key)
        if not methods:
            return [DEFAULT_PAYMENT_METHOD]
        # Stable display order
        order = {k: i for i, k in enumerate(PAYMENT_METHOD_ORDER)}
        methods.sort(key=lambda k: order.get(k, 99))
        return methods

    def payment_method_enabled(self, method):
        return method in self.enabled_payment_methods()

    def format_roll_number(self, n):
        """Build roll string: prefix + zero-padded (optional) numeric part."""
        try:
            n = int(n)
        except (TypeError, ValueError):
            n = 1
        prefix = self.roll_prefix or ''
        try:
            width = int(getattr(self, 'roll_pad_width', None) or 0)
        except (TypeError, ValueError):
            width = 0
        width = max(0, min(width, 8))
        body = str(n).zfill(width) if width >= 2 else str(n)
        return f'{prefix}{body}'

    @property
    def roll_start_display(self):
        return self.format_roll_number(self.roll_start or 1)

    def payment_account_number(self, method):
        method = (method or '').strip().lower()
        if method == 'rocket':
            return self.rocket_account_number
        if method == 'bkash':
            return self.bkash_account_number
        if method == 'nagad':
            return self.nagad_account_number
        if method == 'agrani_bank':
            return self.agrani_account_number
        return None

    @property
    def application_closed_reason(self):
        """None if accepting applications; otherwise a short human-readable reason."""
        if not self.is_cycle_enabled:
            return 'This admission cycle is currently disabled by the administrator.'
        status = (self.status or '').strip().lower()
        if status != 'open':
            if status == 'draft':
                return 'This cycle is still in draft.'
            return 'Applications are closed for this admission cycle.'
        now = _bd_now_naive()
        start = self.apply_start
        end = self.apply_end
        # Tolerate accidental timezone-aware values from the DB driver.
        if start is not None and getattr(start, 'tzinfo', None) is not None:
            start = start.replace(tzinfo=None)
        if end is not None and getattr(end, 'tzinfo', None) is not None:
            end = end.replace(tzinfo=None)
        if start and now < start:
            return (
                'Applications have not started yet'
                f' (opens {format_bd(start, "%d-%m-%Y, %I:%M %p", assume_utc=False)}).'
            )
        if end and now > end:
            return (
                'The application deadline has passed'
                f' ({format_bd(end, "%d-%m-%Y, %I:%M %p", assume_utc=False)}).'
            )
        return None

    def __repr__(self):
        return f"<AdmissionCycle {self.name}>"


class AdmissionCommitteeMember(db.Model):
    """Exam committee member for a cycle; selected from existing app users."""
    __tablename__ = 'admission_committee_member'
    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('admission_cycle.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    position = db.Column(db.String(30), nullable=False, default='member')  # chairman / member / officer
    # Answer-script coding duties, comma-separated: invigilator (links code to
    # roll) and/or examiner (marks by code). NULL = no coding duty.
    coding_duty = db.Column(db.String(20), nullable=True)

    CODING_DUTIES = ('invigilator', 'examiner')

    @property
    def coding_duties(self):
        raw = (self.coding_duty or '').split(',')
        return [d for d in self.CODING_DUTIES if d in {p.strip() for p in raw}]

    def has_coding_duty(self, duty):
        return duty in self.coding_duties

    @classmethod
    def pack_coding_duties(cls, values):
        """Valid duties from a form list, in a fixed order; None when empty."""
        chosen = {str(v or '').strip() for v in values or []}
        duties = [d for d in cls.CODING_DUTIES if d in chosen]
        return ','.join(duties) or None
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('admission_committee_memberships', lazy='dynamic'))

    __table_args__ = (
        db.UniqueConstraint('cycle_id', 'user_id', name='uq_admission_committee_member'),
    )


class AdmissionCandidate(db.Model):
    """Candidate application; account is Application ID + PIN, fully separate from User."""
    __tablename__ = 'admission_candidate'
    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('admission_cycle.id'), nullable=False)
    application_id = db.Column(db.String(40), unique=True, nullable=False, index=True)
    pin_hash = db.Column(db.String(512), nullable=False)

    full_name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(30), nullable=False)
    email = db.Column(db.String(120), nullable=True)
    photo_path = db.Column(db.String(255), nullable=True)
    signature_path = db.Column(db.String(255), nullable=True)  # Applicant signature image
    extra_fields = db.Column(db.Text, nullable=True)  # JSON: form design finalized later

    # Payment (manual verification; no API)
    # agrani_bank | bkash | nagad | rocket
    payment_method = db.Column(db.String(20), nullable=False, default='agrani_bank')
    # Shared by bKash / Nagad / Rocket (MFS)
    rocket_txn_id = db.Column(db.String(60), nullable=True)
    rocket_sender_phone = db.Column(db.String(30), nullable=True)
    bank_slip_txn_no = db.Column(db.String(80), nullable=True)  # Agrani deposit / slip / txn no.
    bank_slip_path = db.Column(db.String(255), nullable=True)   # uploaded deposit slip image
    payment_status = db.Column(db.String(20), nullable=False, default='pending')  # pending / verified / rejected
    payment_note = db.Column(db.String(255), nullable=True)
    verified_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    verified_at = db.Column(db.DateTime, nullable=True)

    # submitted → eligible (exam) → selected (admission) / rejected
    application_status = db.Column(db.String(20), nullable=False, default='submitted')
    roll_no = db.Column(db.String(30), nullable=True)

    # Admission exam marks (committee entry)
    written_marks = db.Column(db.Float, nullable=True)
    viva_marks = db.Column(db.Float, nullable=True)
    total_marks = db.Column(db.Float, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    verifier = db.relationship('User', foreign_keys=[verified_by])
    documents = db.relationship(
        'AdmissionCandidateDocument', backref='candidate', lazy='dynamic',
        cascade='all, delete-orphan', order_by='AdmissionCandidateDocument.id',
    )

    __table_args__ = (
        db.UniqueConstraint('cycle_id', 'roll_no', name='uq_admission_candidate_roll'),
    )

    def set_pin(self, pin):
        self.pin_hash = generate_password_hash(pin, method='pbkdf2:sha512', salt_length=16)

    def check_pin(self, pin):
        return check_password_hash(self.pin_hash, pin)

    @property
    def can_download_admit(self):
        """Eligible when paid, has roll, not rejected, and admit cards are published."""
        if self.payment_status != 'verified' or not self.roll_no:
            return False
        if self.application_status == 'rejected':
            return False
        cycle = self.cycle
        if not cycle:
            return False
        published = cycle.admit_published
        if isinstance(published, str):
            return published.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(published)

    def __repr__(self):
        return f"<AdmissionCandidate {self.application_id}>"


# Merit / nomination list kinds (ordered membership = মেধাক্রম).
MERIT_LIST_KINDS = ('viva', 'final', 'waiting')
MERIT_LIST_KIND_LABELS = {
    'viva': 'Nominated for Viva',
    'final': 'Finally Nominated',
    'waiting': 'Waiting List',
}


class AdmissionWaitingList(db.Model):
    """Named merit/nomination list for a cycle (viva, final, or waiting).

    Member ``position`` is the merit rank (1 = highest).
    Multiple waiting lists are allowed; viva/final are typically one each.
    """
    __tablename__ = 'admission_waiting_list'
    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('admission_cycle.id'), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    # viva | final | waiting
    list_kind = db.Column(db.String(20), nullable=False, default='waiting')
    is_published = db.Column(db.Boolean, nullable=False, default=False)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    # How the list is shown, published and printed: 'merit' (rank) or 'roll'.
    display_order = db.Column(db.String(10), nullable=False, default='merit', server_default='merit')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    members = db.relationship(
        'AdmissionWaitingListMember', backref='waiting_list', lazy='dynamic',
        cascade='all, delete-orphan',
        order_by='AdmissionWaitingListMember.position, AdmissionWaitingListMember.id',
    )

    @property
    def is_list_published(self):
        return AdmissionCycle._flag_true(getattr(self, 'is_published', False))

    @property
    def kind_key(self):
        kind = (getattr(self, 'list_kind', None) or 'waiting').strip().lower()
        return kind if kind in MERIT_LIST_KINDS else 'waiting'

    @property
    def kind_label(self):
        return MERIT_LIST_KIND_LABELS.get(self.kind_key, 'Waiting List')

    @property
    def order_key(self):
        return 'roll' if (getattr(self, 'display_order', None) or '').strip().lower() == 'roll' else 'merit'

    @property
    def order_label(self):
        return 'roll order' if self.order_key == 'roll' else 'merit order'

    def ordered_members(self):
        return (
            self.members
            .order_by(
                AdmissionWaitingListMember.position,
                AdmissionWaitingListMember.id,
            )
            .all()
        )

    def ordered_candidates(self):
        """Candidates in merit-rank order (position then id)."""
        return [row.candidate for row in self.ordered_members() if row.candidate]

    def merit_rows(self):
        """[{rank, candidate}, ...] in মেধাক্রম order."""
        rows = []
        for i, member in enumerate(self.ordered_members(), start=1):
            if not member.candidate:
                continue
            rows.append({
                'rank': member.position or i,
                'candidate': member.candidate,
                'member': member,
            })
        return rows

    def __repr__(self):
        return f"<AdmissionWaitingList {self.id} {self.kind_key}:{self.name}>"


class AdmissionWaitingListMember(db.Model):
    """Ordered membership of a candidate on a waiting list."""
    __tablename__ = 'admission_waiting_list_member'
    id = db.Column(db.Integer, primary_key=True)
    waiting_list_id = db.Column(
        db.Integer, db.ForeignKey('admission_waiting_list.id'), nullable=False, index=True
    )
    candidate_id = db.Column(
        db.Integer, db.ForeignKey('admission_candidate.id'), nullable=False, index=True
    )
    position = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    candidate = db.relationship(
        'AdmissionCandidate',
        backref=db.backref('waiting_list_memberships', lazy='dynamic'),
    )

    __table_args__ = (
        db.UniqueConstraint(
            'waiting_list_id', 'candidate_id', name='uq_admission_waiting_member'
        ),
    )

    def __repr__(self):
        return f"<AdmissionWaitingListMember list={self.waiting_list_id} cand={self.candidate_id}>"


class AdmissionCandidateDocument(db.Model):
    """Attested academic certificate / transcript upload for a candidate."""
    __tablename__ = 'admission_candidate_document'
    id = db.Column(db.Integer, primary_key=True)
    candidate_id = db.Column(
        db.Integer, db.ForeignKey('admission_candidate.id'), nullable=False, index=True
    )
    tag = db.Column(db.String(120), nullable=False)  # e.g. SSC Certificate / custom
    file_path = db.Column(db.String(255), nullable=False)
    original_filename = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(20), nullable=False, default='pending')  # pending/verified/rejected
    note = db.Column(db.String(255), nullable=True)
    verified_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    verified_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    verifier = db.relationship('User', foreign_keys=[verified_by])

    def __repr__(self):
        return f"<AdmissionCandidateDocument {self.id} {self.tag}>"


class AdmissionNotice(db.Model):
    """Committee notice to one candidate or all candidates in a cycle."""
    __tablename__ = 'admission_notice'
    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('admission_cycle.id'), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    # Optional single attachment (PDF/Office/image/txt — same rules as landing files)
    file_path = db.Column(db.String(255), nullable=True)
    original_filename = db.Column(db.String(255), nullable=True)
    file_size = db.Column(db.Integer, nullable=True)
    # all | selected (recipients listed in admission_notice_recipient)
    audience = db.Column(db.String(20), nullable=False, default='selected')
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    @property
    def has_attachment(self):
        return bool(self.file_path)

    cycle = db.relationship(
        'AdmissionCycle',
        backref=db.backref('notices', lazy='dynamic', cascade='all, delete-orphan'),
    )
    creator = db.relationship('User', foreign_keys=[created_by])
    recipients = db.relationship(
        'AdmissionNoticeRecipient', backref='notice', lazy='dynamic',
        cascade='all, delete-orphan',
    )

    def __repr__(self):
        return f"<AdmissionNotice {self.id} cycle={self.cycle_id}>"


class AdmissionNoticeRecipient(db.Model):
    """Per-candidate delivery / read state for an admission notice."""
    __tablename__ = 'admission_notice_recipient'
    id = db.Column(db.Integer, primary_key=True)
    notice_id = db.Column(
        db.Integer, db.ForeignKey('admission_notice.id'), nullable=False, index=True
    )
    candidate_id = db.Column(
        db.Integer, db.ForeignKey('admission_candidate.id'), nullable=False, index=True
    )
    read_at = db.Column(db.DateTime, nullable=True)

    candidate = db.relationship(
        'AdmissionCandidate',
        backref=db.backref('notice_receipts', lazy='dynamic', cascade='all, delete-orphan'),
    )

    __table_args__ = (
        db.UniqueConstraint('notice_id', 'candidate_id', name='uq_admission_notice_recipient'),
    )

    @property
    def is_read(self):
        return self.read_at is not None

    def __repr__(self):
        return f"<AdmissionNoticeRecipient notice={self.notice_id} cand={self.candidate_id}>"


class AdmissionScriptCode(db.Model):
    """Secret link between the code printed on an answer-script cover and its candidate."""
    __tablename__ = 'admission_script_code'
    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('admission_cycle.id'), nullable=False, index=True)
    code = db.Column(db.String(16), unique=True, nullable=False, index=True)
    candidate_id = db.Column(db.Integer, db.ForeignKey('admission_candidate.id'), nullable=True)
    linked_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    linked_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    cycle = db.relationship(
        'AdmissionCycle',
        backref=db.backref('script_codes', lazy='dynamic', cascade='all, delete-orphan'),
    )
    candidate = db.relationship('AdmissionCandidate')

    __table_args__ = (
        db.UniqueConstraint('cycle_id', 'candidate_id', name='uq_admission_script_code_candidate'),
    )


class AdmissionWrittenSheet(db.Model):
    """Written-exam marks entered by code (one sheet per cycle).

    ``marks_data`` follows ExamPaperEvaluation.marks_data: ``questions`` with
    parts and allocated marks, and ``rows`` keyed by code only (never a roll).
    """
    __tablename__ = 'admission_written_sheet'
    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('admission_cycle.id'), nullable=False, unique=True)
    marks_data = db.Column(db.Text, nullable=True)
    updated_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    cycle = db.relationship(
        'AdmissionCycle',
        backref=db.backref('written_sheet', uselist=False, cascade='all, delete-orphan'),
    )


class AdmissionQuestionExaminer(db.Model):
    """A teacher invited to mark one question of the written exam, by code.

    ``question_id`` is the question's id in AdmissionWrittenSheet.marks_data.
    One active (invited or accepted) examiner per question; reassigning
    cancels the previous invitation. The committee can always enter every mark.
    """
    __tablename__ = 'admission_question_examiner'
    STATUSES = ('invited', 'accepted', 'declined', 'cancelled')
    ACTIVE = ('invited', 'accepted')

    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('admission_cycle.id'), nullable=False, index=True)
    question_id = db.Column(db.String(40), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    invited_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    status = db.Column(db.String(20), nullable=False, default='invited')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    responded_at = db.Column(db.DateTime, nullable=True)

    cycle = db.relationship(
        'AdmissionCycle',
        backref=db.backref('question_examiners', lazy='dynamic', cascade='all, delete-orphan'),
    )
    user = db.relationship('User', foreign_keys=[user_id])
    inviter = db.relationship('User', foreign_keys=[invited_by])
