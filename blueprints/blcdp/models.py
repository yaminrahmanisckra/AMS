from datetime import datetime

from extensions import db


class BLCDPFrameworkVersion(db.Model):
    __tablename__ = 'blcdp_framework_version'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    version = db.Column(db.String(30), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default='draft', index=True)
    effective_from = db.Column(db.DateTime, nullable=True)
    published_at = db.Column(db.DateTime, nullable=True)
    published_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('window_id', 'version', name='uq_blcdp_framework_version'),
    )


class BLCDPStage(db.Model):
    __tablename__ = 'blcdp_stage'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=True, index=True)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    name_bn = db.Column(db.String(100), nullable=True)
    description = db.Column(db.Text, nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('window_id', 'framework_version_id', 'code', name='uq_blcdp_stage_code'),
    )


class BLCDPDomain(db.Model):
    __tablename__ = 'blcdp_domain'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    code = db.Column(db.String(50), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    name_bn = db.Column(db.String(150), nullable=True)
    description = db.Column(db.Text, nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_mvp = db.Column(db.Boolean, nullable=False, default=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    subcompetencies = db.relationship(
        'BLCDPSubCompetency',
        backref='domain',
        lazy='selectin',
        cascade='all',
        order_by='BLCDPSubCompetency.sort_order',
    )

    __table_args__ = (
        db.UniqueConstraint('window_id', 'framework_version_id', 'code', name='uq_blcdp_domain_code'),
    )


class BLCDPSubCompetency(db.Model):
    __tablename__ = 'blcdp_subcompetency'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    domain_id = db.Column(db.Integer, db.ForeignKey('blcdp_domain.id'), nullable=False, index=True)
    code = db.Column(db.String(60), nullable=False)
    name = db.Column(db.String(180), nullable=False)
    name_bn = db.Column(db.String(180), nullable=True)
    description = db.Column(db.Text, nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    indicators = db.relationship(
        'BLCDPIndicator',
        backref='subcompetency',
        lazy='selectin',
        cascade='all',
        order_by='BLCDPIndicator.sort_order',
    )

    __table_args__ = (
        db.UniqueConstraint('window_id', 'framework_version_id', 'code', name='uq_blcdp_subcompetency_code'),
    )


class BLCDPIndicator(db.Model):
    __tablename__ = 'blcdp_indicator'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    subcompetency_id = db.Column(db.Integer, db.ForeignKey('blcdp_subcompetency.id'), nullable=False, index=True)
    code = db.Column(db.String(70), nullable=False)
    observable_behavior = db.Column(db.Text, nullable=False)
    observable_behavior_bn = db.Column(db.Text, nullable=True)
    evidence_type = db.Column(db.String(100), nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('window_id', 'framework_version_id', 'code', name='uq_blcdp_indicator_code'),
    )


class BLCDPStageMapping(db.Model):
    __tablename__ = 'blcdp_stage_mapping'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    stage_id = db.Column(db.Integer, db.ForeignKey('blcdp_stage.id'), nullable=False, index=True)
    subcompetency_id = db.Column(db.Integer, db.ForeignKey('blcdp_subcompetency.id'), nullable=False, index=True)
    emphasis = db.Column(db.String(20), nullable=False, default='expected')
    stage_descriptor = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint(
            'window_id',
            'framework_version_id',
            'stage_id',
            'subcompetency_id',
            name='uq_blcdp_stage_subcompetency',
        ),
    )


class BLCDPAssessment(db.Model):
    __tablename__ = 'blcdp_assessment'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    generated_for_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    code = db.Column(db.String(60), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    title_bn = db.Column(db.String(200), nullable=True)
    assessment_type = db.Column(db.String(30), nullable=False, default='initial_diagnostic')
    instructions = db.Column(db.Text, nullable=True)
    stage_id = db.Column(db.Integer, db.ForeignKey('blcdp_stage.id'), nullable=True, index=True)
    version = db.Column(db.String(30), nullable=False, default='1.0')
    status = db.Column(db.String(20), nullable=False, default='draft', index=True)
    ai_provider = db.Column(db.String(30), nullable=True)
    ai_model_name = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    items = db.relationship(
        'BLCDPAssessmentItem',
        backref='assessment',
        lazy='selectin',
        cascade='all',
        order_by='BLCDPAssessmentItem.sort_order',
    )

    __table_args__ = (
        db.UniqueConstraint('window_id', 'framework_version_id', 'code', 'version', name='uq_blcdp_assessment'),
    )


class BLCDPAssessmentItem(db.Model):
    __tablename__ = 'blcdp_assessment_item'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment.id'), nullable=False, index=True)
    subcompetency_id = db.Column(db.Integer, db.ForeignKey('blcdp_subcompetency.id'), nullable=False, index=True)
    code = db.Column(db.String(70), nullable=False)
    item_type = db.Column(db.String(30), nullable=False, default='multiple_choice')
    prompt = db.Column(db.Text, nullable=False)
    prompt_bn = db.Column(db.Text, nullable=True)
    options_json = db.Column(db.Text, nullable=True)
    correct_answer = db.Column(db.Text, nullable=True)
    rubric_json = db.Column(db.Text, nullable=True)
    max_score = db.Column(db.Integer, nullable=False, default=1)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    subcompetency = db.relationship('BLCDPSubCompetency')

    __table_args__ = (
        db.UniqueConstraint('assessment_id', 'code', name='uq_blcdp_assessment_item'),
    )


class BLCDPAssessmentAttempt(db.Model):
    __tablename__ = 'blcdp_assessment_attempt'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment.id'), nullable=False, index=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    stage_id = db.Column(db.Integer, db.ForeignKey('blcdp_stage.id'), nullable=True, index=True)
    status = db.Column(db.String(20), nullable=False, default='started', index=True)
    started_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    submitted_at = db.Column(db.DateTime, nullable=True)
    scored_at = db.Column(db.DateTime, nullable=True)
    scoring_version = db.Column(db.String(30), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    responses = db.relationship(
        'BLCDPAssessmentResponse',
        backref='attempt',
        lazy='dynamic',
        cascade='all',
    )


class BLCDPDiagnosticAssignment(db.Model):
    __tablename__ = 'blcdp_diagnostic_assignment'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment.id'), nullable=False, index=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    assigned_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment_attempt.id'), nullable=True)
    status = db.Column(db.String(20), nullable=False, default='assigned', index=True)
    clipboard_allowed = db.Column(db.Boolean, nullable=False, default=True, server_default='1')
    generation_error = db.Column(db.Text, nullable=True)
    due_at = db.Column(db.DateTime, nullable=True)
    assigned_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    started_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    assessment = db.relationship('BLCDPAssessment')
    student = db.relationship('User', foreign_keys=[student_user_id])
    attempt = db.relationship('BLCDPAssessmentAttempt', foreign_keys=[attempt_id])

    __table_args__ = (
        db.UniqueConstraint('attempt_id', name='uq_blcdp_diagnostic_assignment_attempt'),
    )


class BLCDPAssessmentResponse(db.Model):
    __tablename__ = 'blcdp_assessment_response'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment_attempt.id'), nullable=False, index=True)
    item_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment_item.id'), nullable=False, index=True)
    response_text = db.Column(db.Text, nullable=True)
    selected_option = db.Column(db.String(100), nullable=True)
    score = db.Column(db.Float, nullable=True)
    max_score = db.Column(db.Integer, nullable=True)
    score_status = db.Column(db.String(20), nullable=False, default='pending')
    evidence_json = db.Column(db.Text, nullable=True)
    submitted_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('attempt_id', 'item_id', name='uq_blcdp_attempt_item'),
    )


class BLCDPCompetencyEvidence(db.Model):
    __tablename__ = 'blcdp_competency_evidence'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment_attempt.id'), nullable=False, index=True)
    response_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment_response.id'), nullable=False, index=True)
    subcompetency_id = db.Column(db.Integer, db.ForeignKey('blcdp_subcompetency.id'), nullable=False, index=True)
    indicator_id = db.Column(db.Integer, db.ForeignKey('blcdp_indicator.id'), nullable=True, index=True)
    score = db.Column(db.Float, nullable=True)
    max_score = db.Column(db.Integer, nullable=True)
    evidence_type = db.Column(db.String(30), nullable=False)
    evidence_summary = db.Column(db.Text, nullable=True)
    measurement_status = db.Column(db.String(20), nullable=False, default='provisional')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class BLCDPCompetencyProfile(db.Model):
    __tablename__ = 'blcdp_competency_profile'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment_attempt.id'), nullable=False, unique=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    profile_json = db.Column(db.Text, nullable=False)
    development_priorities_json = db.Column(db.Text, nullable=True)
    measurement_notes = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default='provisional')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class BLCDPTask(db.Model):
    __tablename__ = 'blcdp_task'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    subcompetency_id = db.Column(db.Integer, db.ForeignKey('blcdp_subcompetency.id'), nullable=False, index=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    code = db.Column(db.String(70), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    instructions = db.Column(db.Text, nullable=False)
    learning_objective = db.Column(db.Text, nullable=True)
    difficulty = db.Column(db.String(20), nullable=False, default='foundation')
    estimated_minutes = db.Column(db.Integer, nullable=False, default=30)
    submission_type = db.Column(db.String(30), nullable=False, default='text')
    completion_rule = db.Column(db.Text, nullable=True)
    progression_rule = db.Column(db.Text, nullable=True)
    resources_json = db.Column(db.Text, nullable=True)
    # Answer Guideline: the structure the answer uses (irac, creac, ...) and its Bloom level.
    answer_structure = db.Column(db.String(30), nullable=True)
    bloom_level = db.Column(db.String(20), nullable=True)
    version = db.Column(db.String(30), nullable=False, default='1.0')
    status = db.Column(db.String(20), nullable=False, default='draft', index=True)
    ai_provider = db.Column(db.String(30), nullable=True)
    ai_model_name = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    subcompetency = db.relationship('BLCDPSubCompetency')

    __table_args__ = (
        db.UniqueConstraint('window_id', 'framework_version_id', 'code', 'version', name='uq_blcdp_task'),
    )


class BLCDPTaskPrerequisite(db.Model):
    __tablename__ = 'blcdp_task_prerequisite'

    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey('blcdp_task.id'), nullable=False, index=True)
    prerequisite_subcompetency_id = db.Column(db.Integer, db.ForeignKey('blcdp_subcompetency.id'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('task_id', 'prerequisite_subcompetency_id', name='uq_blcdp_task_prerequisite'),
    )


class BLCDPDevelopmentPlan(db.Model):
    __tablename__ = 'blcdp_development_plan'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    source_attempt_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment_attempt.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default='proposed', index=True)
    rationale_json = db.Column(db.Text, nullable=True)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    approved_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    entries = db.relationship(
        'BLCDPPlanEntry',
        backref='plan',
        lazy='selectin',
        cascade='all',
        order_by='BLCDPPlanEntry.sequence',
    )


class BLCDPPlanEntry(db.Model):
    __tablename__ = 'blcdp_plan_entry'

    id = db.Column(db.Integer, primary_key=True)
    plan_id = db.Column(db.Integer, db.ForeignKey('blcdp_development_plan.id'), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey('blcdp_task.id'), nullable=False, index=True)
    sequence = db.Column(db.Integer, nullable=False, default=1)
    status = db.Column(db.String(20), nullable=False, default='proposed')
    due_at = db.Column(db.DateTime, nullable=True)
    teacher_override = db.Column(db.Boolean, nullable=False, default=False)
    # Set when the teacher finalizes the entry's task: 'mastered' or 'more_practice'.
    mastery_status = db.Column(db.String(20), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    task = db.relationship('BLCDPTask')

    __table_args__ = (
        db.UniqueConstraint('plan_id', 'task_id', name='uq_blcdp_plan_task'),
    )


class BLCDPTaskAssignment(db.Model):
    __tablename__ = 'blcdp_task_assignment'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    plan_entry_id = db.Column(db.Integer, db.ForeignKey('blcdp_plan_entry.id'), nullable=True, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey('blcdp_task.id'), nullable=False, index=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    assigned_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    status = db.Column(db.String(30), nullable=False, default='assigned', index=True)
    due_at = db.Column(db.DateTime, nullable=True)
    assigned_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    started_at = db.Column(db.DateTime, nullable=True)
    submitted_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    deadline_extended_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    task = db.relationship('BLCDPTask')
    student = db.relationship('User', foreign_keys=[student_user_id])

    __table_args__ = (
        db.UniqueConstraint('plan_entry_id', 'student_user_id', name='uq_blcdp_assignment_plan_student'),
    )


class BLCDPSubmission(db.Model):
    __tablename__ = 'blcdp_submission'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    assignment_id = db.Column(db.Integer, db.ForeignKey('blcdp_task_assignment.id'), nullable=False, index=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    status = db.Column(db.String(30), nullable=False, default='draft', index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    versions = db.relationship(
        'BLCDPSubmissionVersion',
        backref='submission',
        lazy='selectin',
        cascade='all',
        order_by='BLCDPSubmissionVersion.version_number',
    )


class BLCDPSubmissionVersion(db.Model):
    __tablename__ = 'blcdp_submission_version'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    submission_id = db.Column(db.Integer, db.ForeignKey('blcdp_submission.id'), nullable=False, index=True)
    version_number = db.Column(db.Integer, nullable=False)
    text_content = db.Column(db.Text, nullable=True)
    file_name = db.Column(db.String(255), nullable=True)
    file_path = db.Column(db.String(500), nullable=True)
    submitted_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    submitted_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    source_status = db.Column(db.String(30), nullable=False, default='submitted')

    __table_args__ = (
        db.UniqueConstraint('submission_id', 'version_number', name='uq_blcdp_submission_version'),
    )


class BLCDPRubric(db.Model):
    __tablename__ = 'blcdp_rubric'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    subcompetency_id = db.Column(db.Integer, db.ForeignKey('blcdp_subcompetency.id'), nullable=False, index=True)
    code = db.Column(db.String(70), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    version = db.Column(db.String(30), nullable=False, default='1.0')
    status = db.Column(db.String(20), nullable=False, default='draft')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('window_id', 'framework_version_id', 'code', 'version', name='uq_blcdp_rubric'),
    )


class BLCDPRubricCriterion(db.Model):
    __tablename__ = 'blcdp_rubric_criterion'

    id = db.Column(db.Integer, primary_key=True)
    rubric_id = db.Column(db.Integer, db.ForeignKey('blcdp_rubric.id'), nullable=False, index=True)
    code = db.Column(db.String(50), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=False)
    max_score = db.Column(db.Integer, nullable=False, default=1)
    sort_order = db.Column(db.Integer, nullable=False, default=1)

    __table_args__ = (
        db.UniqueConstraint('rubric_id', 'code', name='uq_blcdp_rubric_criterion'),
    )


class BLCDPEvaluationJob(db.Model):
    __tablename__ = 'blcdp_evaluation_job'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    # 'submission' scores a task submission; 'diagnostic' scores the written
    # answers of a diagnostic attempt.
    job_type = db.Column(db.String(20), nullable=False, default='submission', server_default='submission', index=True)
    submission_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_submission_version.id'), nullable=True, index=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment_attempt.id'), nullable=True, index=True)
    status = db.Column(db.String(20), nullable=False, default='pending', index=True)
    provider = db.Column(db.String(30), nullable=True)
    model_name = db.Column(db.String(100), nullable=True)
    prompt_version = db.Column(db.String(30), nullable=False, default='blcdp-eval-v1')
    rubric_id = db.Column(db.Integer, db.ForeignKey('blcdp_rubric.id'), nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class BLCDPEvaluation(db.Model):
    __tablename__ = 'blcdp_evaluation'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    job_id = db.Column(db.Integer, db.ForeignKey('blcdp_evaluation_job.id'), nullable=False, unique=True)
    submission_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_submission_version.id'), nullable=False, index=True)
    rubric_id = db.Column(db.Integer, db.ForeignKey('blcdp_rubric.id'), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='provisional', index=True)
    score_json = db.Column(db.Text, nullable=False)
    feedback_json = db.Column(db.Text, nullable=False)
    confidence = db.Column(db.String(20), nullable=True)
    provider = db.Column(db.String(30), nullable=True)
    model_name = db.Column(db.String(100), nullable=True)
    prompt_version = db.Column(db.String(30), nullable=False)
    rubric_version = db.Column(db.String(30), nullable=False)
    reviewed_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    teacher_override_json = db.Column(db.Text, nullable=True)
    # True when the AI's decision was applied without waiting for a teacher.
    auto_applied = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    # Why the teacher should look at it (low_confidence, borderline, sample); NULL if not flagged.
    flag_reason = db.Column(db.String(30), nullable=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class BLCDPPilot(db.Model):
    __tablename__ = 'blcdp_pilot'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    code = db.Column(db.String(50), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    stage_id = db.Column(db.Integer, db.ForeignKey('blcdp_stage.id'), nullable=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='draft', index=True)
    starts_at = db.Column(db.DateTime, nullable=True)
    ends_at = db.Column(db.DateTime, nullable=True)
    target_participants = db.Column(db.Integer, nullable=False, default=0)
    protocol_version = db.Column(db.String(30), nullable=False, default='1.0')
    readiness_json = db.Column(db.Text, nullable=True)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('window_id', 'code', name='uq_blcdp_pilot_code'),
    )


class BLCDPPilotParticipant(db.Model):
    __tablename__ = 'blcdp_pilot_participant'

    id = db.Column(db.Integer, primary_key=True)
    pilot_id = db.Column(db.Integer, db.ForeignKey('blcdp_pilot.id'), nullable=False, index=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default='invited', index=True)
    consent_status = db.Column(db.String(20), nullable=False, default='pending')
    consented_at = db.Column(db.DateTime, nullable=True)
    withdrawn_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    student = db.relationship('User', foreign_keys=[student_user_id])
    pilot = db.relationship('BLCDPPilot')

    __table_args__ = (
        db.UniqueConstraint('pilot_id', 'student_user_id', name='uq_blcdp_pilot_student'),
    )


class BLCDPValidationStudy(db.Model):
    __tablename__ = 'blcdp_validation_study'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    pilot_id = db.Column(db.Integer, db.ForeignKey('blcdp_pilot.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False, index=True)
    code = db.Column(db.String(60), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    study_type = db.Column(db.String(40), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='planned')
    protocol_version = db.Column(db.String(30), nullable=False, default='1.0')
    summary_json = db.Column(db.Text, nullable=True)
    started_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('window_id', 'pilot_id', 'code', name='uq_blcdp_validation_study'),
    )


class BLCDPFairnessEvent(db.Model):
    __tablename__ = 'blcdp_fairness_event'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    pilot_id = db.Column(db.Integer, db.ForeignKey('blcdp_pilot.id'), nullable=True, index=True)
    evaluation_id = db.Column(db.Integer, db.ForeignKey('blcdp_evaluation.id'), nullable=True, index=True)
    event_type = db.Column(db.String(50), nullable=False)
    severity = db.Column(db.String(20), nullable=False, default='review')
    details_json = db.Column(db.Text, nullable=True)
    disposition = db.Column(db.String(30), nullable=False, default='open')
    reviewed_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class BLCDPExpansionGate(db.Model):
    __tablename__ = 'blcdp_expansion_gate'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    framework_version_id = db.Column(db.Integer, db.ForeignKey('blcdp_framework_version.id'), nullable=False)
    target = db.Column(db.String(100), nullable=False)
    gate_status = db.Column(db.String(20), nullable=False, default='blocked')
    evidence_json = db.Column(db.Text, nullable=True)
    approved_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('window_id', 'framework_version_id', 'target', name='uq_blcdp_expansion_gate'),
    )


class BLCDPMessage(db.Model):
    """Teacher/student messages scoped to one student or one batch."""
    __tablename__ = 'blcdp_message'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    thread_type = db.Column(db.String(10), nullable=False, index=True)  # student | batch
    student_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    batch_name = db.Column(db.String(120), nullable=True, index=True)
    sender_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)

    sender = db.relationship('User', foreign_keys=[sender_user_id])


class BLCDPLearningCycle(db.Model):
    """One round of the learning cycle for one student.

    A round starts with a diagnostic assignment and moves through scoring,
    plan review and tasks until every planned competency is mastered or the
    teacher closes it.
    """
    __tablename__ = 'blcdp_learning_cycle'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    stage_id = db.Column(db.Integer, db.ForeignKey('blcdp_stage.id'), nullable=True, index=True)
    round_number = db.Column(db.Integer, nullable=False, default=1)
    diagnostic_assignment_id = db.Column(
        db.Integer, db.ForeignKey('blcdp_diagnostic_assignment.id'), nullable=False, unique=True,
    )
    attempt_id = db.Column(db.Integer, db.ForeignKey('blcdp_assessment_attempt.id'), nullable=True, index=True)
    plan_id = db.Column(db.Integer, db.ForeignKey('blcdp_development_plan.id'), nullable=True, index=True)
    previous_cycle_id = db.Column(db.Integer, db.ForeignKey('blcdp_learning_cycle.id'), nullable=True)
    status = db.Column(db.String(30), nullable=False, default='test_preparing', index=True)
    closure_note = db.Column(db.Text, nullable=True)
    started_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    student = db.relationship('User', foreign_keys=[student_user_id])
    stage = db.relationship('BLCDPStage')
    diagnostic_assignment = db.relationship('BLCDPDiagnosticAssignment')
    plan = db.relationship('BLCDPDevelopmentPlan')


class BLCDPTutorMessage(db.Model):
    """AI tutor exchange inside a task: a hint request or a draft check."""
    __tablename__ = 'blcdp_tutor_message'

    id = db.Column(db.Integer, primary_key=True)
    window_id = db.Column(db.Integer, db.ForeignKey('operational_window.id'), nullable=True, index=True)
    assignment_id = db.Column(db.Integer, db.ForeignKey('blcdp_task_assignment.id'), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)  # hint | check
    role = db.Column(db.String(10), nullable=False)  # student | ai
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
