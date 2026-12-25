import json
from datetime import datetime

from extensions import db

from .models import (
    BLCDPAssessment,
    BLCDPAssessmentItem,
    BLCDPDomain,
    BLCDPFrameworkVersion,
    BLCDPIndicator,
    BLCDPStage,
    BLCDPStageMapping,
    BLCDPSubCompetency,
    BLCDPTask,
    BLCDPTaskPrerequisite,
    BLCDPRubric,
    BLCDPRubricCriterion,
)


STAGES = [
    ('pre_law', 'Pre-Law Aptitude and Readiness', 'Assesses readiness and relevant aptitude without requiring prior legal knowledge.'),
    ('foundation', 'Foundation Legal Competency', 'Develops foundational legal concepts and academic capabilities.'),
    ('intermediate', 'Intermediate Legal Competency', 'Develops independent analysis and application of legal knowledge.'),
    ('advanced', 'Advanced Legal Competency', 'Develops advanced, integrated and professionally relevant competencies.'),
]

MVP_DOMAINS = [
    (
        'reading_comprehension',
        'Reading and Comprehension',
        'Understands, summarises and evaluates written information.',
        [
            ('main_ideas', 'Main ideas and supporting details', 'Identifies the central claim and the evidence used to support it.'),
            ('inference', 'Inference and interpretation', 'Draws supportable conclusions from textual evidence.'),
            ('source_evaluation', 'Source evaluation', 'Examines relevance, authority and limitations of a source.'),
        ],
    ),
    (
        'writing_argumentation',
        'Writing and Argumentation',
        'Constructs clear, coherent and evidence-based written arguments.',
        [
            ('argument_structure', 'Argument structure', 'Organises claims, reasons and evidence into a connected argument.'),
            ('academic_writing', 'Academic writing', 'Uses clear, formal and appropriately referenced written communication.'),
            ('counterargument', 'Counterargument and rebuttal', 'Recognises and responds fairly to competing positions.'),
        ],
    ),
    (
        'cognitive_logical_reasoning',
        'Cognitive and Logical Reasoning',
        'Uses logic, inference and critical thinking to evaluate information and arguments.',
        [
            ('deductive_reasoning', 'Deductive reasoning', 'Checks whether a conclusion follows from stated premises.'),
            ('inductive_reasoning', 'Inductive reasoning', 'Evaluates whether evidence reasonably supports a general conclusion.'),
            ('fallacy_detection', 'Argument evaluation', 'Identifies unsupported assumptions and relevant reasoning errors.'),
        ],
    ),
    (
        'information_research',
        'Information Management and Research Fundamentals',
        'Finds, organises, cites and verifies information responsibly.',
        [
            ('search_strategy', 'Search and discovery', 'Uses purposeful search strategies and appropriate information sources.'),
            ('source_verification', 'Source verification', 'Checks authority, currency, accuracy and relevance.'),
            ('citation_management', 'Citation and traceability', 'Records sources and citations consistently and traceably.'),
        ],
    ),
]


def seed_phase_a_framework(window_id=None):
    """Idempotently seed the proposed Phase A MVP framework as published data."""
    version = BLCDPFrameworkVersion.query.filter_by(
        window_id=window_id,
        version='0.1.0-mvp',
    ).first()
    if version is None:
        version = BLCDPFrameworkVersion(
            window_id=window_id,
            version='0.1.0-mvp',
            title='BLCDP Initial MVP Competency Framework',
            description=(
                'Proposed foundation for a controlled pilot. '
                'Requires academic, psychometric, legal and technical validation.'
            ),
            status='draft',
        )
        db.session.add(version)
        db.session.flush()

    stage_rows = {}
    for index, (code, name, description) in enumerate(STAGES, start=1):
        stage = BLCDPStage.query.filter_by(
            window_id=window_id,
            framework_version_id=version.id,
            code=code,
        ).first()
        if stage is None:
            stage = BLCDPStage(
                window_id=window_id,
                framework_version_id=version.id,
                code=code,
                name=name,
                description=description,
                sort_order=index,
            )
            db.session.add(stage)
            db.session.flush()
        stage_rows[code] = stage

    for domain_index, (domain_code, domain_name, domain_description, subcompetencies) in enumerate(MVP_DOMAINS, start=1):
        domain = BLCDPDomain.query.filter_by(
            window_id=window_id,
            framework_version_id=version.id,
            code=domain_code,
        ).first()
        if domain is None:
            domain = BLCDPDomain(
                window_id=window_id,
                framework_version_id=version.id,
                code=domain_code,
                name=domain_name,
                description=domain_description,
                sort_order=domain_index,
                is_mvp=True,
            )
            db.session.add(domain)
            db.session.flush()

        for sub_index, (sub_code, sub_name, sub_description) in enumerate(subcompetencies, start=1):
            full_sub_code = f'{domain_code}.{sub_code}'
            subcompetency = BLCDPSubCompetency.query.filter_by(
                window_id=window_id,
                framework_version_id=version.id,
                code=full_sub_code,
            ).first()
            if subcompetency is None:
                subcompetency = BLCDPSubCompetency(
                    window_id=window_id,
                    framework_version_id=version.id,
                    domain_id=domain.id,
                    code=full_sub_code,
                    name=sub_name,
                    description=sub_description,
                    sort_order=sub_index,
                )
                db.session.add(subcompetency)
                db.session.flush()

            indicator_code = f'{full_sub_code}.observable'
            indicator = BLCDPIndicator.query.filter_by(
                window_id=window_id,
                framework_version_id=version.id,
                code=indicator_code,
            ).first()
            if indicator is None:
                db.session.add(BLCDPIndicator(
                    window_id=window_id,
                    framework_version_id=version.id,
                    subcompetency_id=subcompetency.id,
                    code=indicator_code,
                    observable_behavior=(
                        f'Demonstrates {sub_name.lower()} through a specific, '
                        'traceable response or completed task evidence.'
                    ),
                    evidence_type='written_submission',
                    sort_order=1,
                ))

            for stage_code, stage in stage_rows.items():
                emphasis = 'foundation' if stage_code in ('pre_law', 'foundation') else 'expected'
                mapping = BLCDPStageMapping.query.filter_by(
                    window_id=window_id,
                    framework_version_id=version.id,
                    stage_id=stage.id,
                    subcompetency_id=subcompetency.id,
                ).first()
                if mapping is None:
                    db.session.add(BLCDPStageMapping(
                        window_id=window_id,
                        framework_version_id=version.id,
                        stage_id=stage.id,
                        subcompetency_id=subcompetency.id,
                        emphasis=emphasis,
                        stage_descriptor=f'{sub_name} at the {stage.name} level.',
                    ))

    if version.status != 'published':
        version.status = 'published'
        version.published_at = datetime.utcnow()
    db.session.commit()
    return version


def seed_phase_b_assessment(window_id=None):
    """Seed one initial diagnostic assessment for the Phase A MVP framework."""
    version = BLCDPFrameworkVersion.query.filter_by(
        window_id=window_id,
        version='0.1.0-mvp',
    ).first()
    if version is None:
        version = seed_phase_a_framework(window_id=window_id)

    assessment = BLCDPAssessment.query.filter_by(
        window_id=window_id,
        framework_version_id=version.id,
        code='initial-mvp-diagnostic',
        version='1.0',
    ).first()
    if assessment is None:
        stage = BLCDPStage.query.filter_by(
            window_id=window_id,
            framework_version_id=version.id,
            code='foundation',
        ).first()
        assessment = BLCDPAssessment(
            window_id=window_id,
            framework_version_id=version.id,
            code='initial-mvp-diagnostic',
            title='BLCDP Initial MVP Diagnostic',
            assessment_type='initial_diagnostic',
            instructions=(
                'Answer each item carefully. This diagnostic is for development planning, '
                'not a judgment of permanent ability.'
            ),
            stage_id=stage.id if stage else None,
            version='1.0',
            status='draft',
        )
        db.session.add(assessment)
        db.session.flush()

    subcompetencies = (
        BLCDPSubCompetency.query
        .filter_by(framework_version_id=version.id, is_active=True)
        .order_by(BLCDPSubCompetency.id.asc())
        .all()
    )

    item_specs = [
        (
            'Which statement is the central claim?',
            ['A supporting detail', 'The main conclusion', 'An unrelated example', 'A source citation'],
            'B',
        ),
        (
            'Which action best supports a reading inference?',
            ['Rely only on prior assumptions', 'Use evidence stated in the passage', 'Repeat the title', 'Remove context'],
            'B',
        ),
        (
            'Which sentence gives the strongest evidence that a source is relevant?',
            ['It has a colourful cover', 'It directly addresses the stated question', 'It is easy to find', 'It uses a familiar name'],
            'B',
        ),
        (
            'In a written argument, which element connects reasons to a claim?',
            ['An unrelated anecdote', 'Clear reasoning and support', 'A longer introduction', 'A decorative heading'],
            'B',
        ),
        (
            'Briefly explain how a claim and its supporting evidence should be connected.',
            None,
            None,
        ),
        (
            'Which practice makes a counterargument more effective?',
            ['Misrepresenting the opposing view', 'Addressing the strongest opposing reason fairly', 'Ignoring the other view', 'Repeating the same claim'],
            'B',
        ),
        (
            'If all laws require rules and this system is a law, what is the most reasonable conclusion?',
            ['The system may be unrelated', 'The system requires rules', 'The system is always valid', 'No conclusion is possible'],
            'B',
        ),
        (
            'Which result weakens an inductive conclusion?',
            ['More relevant evidence', 'A contradictory pattern', 'A representative sample', 'A clear explanation'],
            'B',
        ),
        (
            'Which statement contains an unsupported assumption?',
            ['This follows because the rule is stated', 'Everyone agrees, therefore the claim is true', 'The evidence is incomplete, so we cannot decide', 'The conclusion has two supporting reasons'],
            'B',
        ),
        (
            'Which search strategy is most purposeful?',
            ['Open the first result and stop', 'Use specific terms tied to the question', 'Search every available term', 'Use only social media'],
            'B',
        ),
        (
            'Before using a source, which check is most important?',
            ['Authority and relevance', 'Page colour', 'Word count alone', 'Popularity of the website'],
            'A',
        ),
        (
            'Which record best supports source traceability?',
            ['A complete author-title-source citation', 'A remembered website name', 'A copied first sentence', 'No source information'],
            'A',
        ),
    ]

    option_labels = ['A', 'B', 'C', 'D']
    for index, subcompetency in enumerate(subcompetencies, start=1):
        prompt, options, correct_answer = item_specs[index - 1]
        code = f'initial.{subcompetency.code}'
        item = BLCDPAssessmentItem.query.filter_by(
            assessment_id=assessment.id,
            code=code,
        ).first()
        item_type = 'short_text' if options is None else 'multiple_choice'
        if item is None:
            item = BLCDPAssessmentItem(
                window_id=window_id,
                framework_version_id=version.id,
                assessment_id=assessment.id,
                subcompetency_id=subcompetency.id,
                code=code,
            )
            db.session.add(item)

        item.subcompetency_id = subcompetency.id
        item.item_type = item_type
        item.prompt = prompt
        item.options_json = (
            json.dumps([
                {'key': option_labels[i], 'text': option}
                for i, option in enumerate(options)
            ], ensure_ascii=False)
            if options else None
        )
        item.correct_answer = correct_answer
        item.rubric_json = None
        item.max_score = 1
        item.sort_order = index
        item.is_active = True

    assessment.status = 'published'
    db.session.commit()
    return assessment


def seed_phase_c_tasks(window_id=None):
    """Seed an initial approved task for every MVP sub-competency."""
    version = BLCDPFrameworkVersion.query.filter_by(
        window_id=window_id,
        version='0.1.0-mvp',
    ).first()
    if version is None:
        version = seed_phase_a_framework(window_id=window_id)

    subcompetencies = (
        BLCDPSubCompetency.query
        .filter_by(framework_version_id=version.id, is_active=True)
        .order_by(BLCDPSubCompetency.id.asc())
        .all()
    )
    for subcompetency in subcompetencies:
        code = f'task.{subcompetency.code}'
        task = BLCDPTask.query.filter_by(
            window_id=window_id,
            framework_version_id=version.id,
            code=code,
            version='1.0',
        ).first()
        if task is None:
            task = BLCDPTask(
                window_id=window_id,
                framework_version_id=version.id,
                subcompetency_id=subcompetency.id,
                code=code,
                version='1.0',
            )
            db.session.add(task)
        task.title = f'Develop {subcompetency.name}'
        task.instructions = (
            f'Complete one focused practice activity for {subcompetency.name.lower()}. '
            'Use a specific example, explain the evidence supporting your response, '
            'and submit a traceable revision-ready result.'
        )
        task.learning_objective = subcompetency.description
        task.difficulty = 'foundation'
        task.estimated_minutes = 30
        task.submission_type = 'text'
        task.completion_rule = 'Submit a complete response and address teacher feedback.'
        task.progression_rule = 'Proceeds to a comparable reassessment after teacher approval.'
        task.status = 'approved'

    db.session.commit()
    return BLCDPTask.query.filter_by(
        framework_version_id=version.id,
        status='approved',
    ).count()


def seed_phase_e_rubrics(window_id=None):
    version = BLCDPFrameworkVersion.query.filter_by(
        window_id=window_id,
        version='0.1.0-mvp',
    ).first()
    if version is None:
        version = seed_phase_a_framework(window_id=window_id)

    subcompetencies = (
        BLCDPSubCompetency.query
        .filter_by(framework_version_id=version.id, is_active=True)
        .order_by(BLCDPSubCompetency.id.asc())
        .all()
    )
    for subcompetency in subcompetencies:
        code = f'rubric.{subcompetency.code}'
        rubric = BLCDPRubric.query.filter_by(
            window_id=window_id,
            framework_version_id=version.id,
            subcompetency_id=subcompetency.id,
            code=code,
            version='1.0',
        ).first()
        if rubric is None:
            rubric = BLCDPRubric(
                window_id=window_id,
                framework_version_id=version.id,
                subcompetency_id=subcompetency.id,
                code=code,
                title=f'{subcompetency.name} Development Rubric',
                version='1.0',
            )
            db.session.add(rubric)
            db.session.flush()
        rubric.status = 'approved'

        criteria = [
            ('accuracy', 'Accuracy and relevance', 'The response addresses the task accurately and uses relevant evidence.'),
            ('reasoning', 'Reasoning and organization', 'The response explains its reasoning clearly and follows a coherent structure.'),
            ('correction', 'Actionable improvement', 'The response identifies specific, constructive corrections or next steps.'),
        ]
        for sort_order, (criterion_code, title, description) in enumerate(criteria, start=1):
            criterion = BLCDPRubricCriterion.query.filter_by(
                rubric_id=rubric.id,
                code=criterion_code,
            ).first()
            if criterion is None:
                criterion = BLCDPRubricCriterion(
                    rubric_id=rubric.id,
                    code=criterion_code,
                )
                db.session.add(criterion)
            criterion.title = title
            criterion.description = description
            criterion.max_score = 4
            criterion.sort_order = sort_order

    db.session.commit()
    return len(subcompetencies)


# ---------------------------------------------------------------------------
# Law framework (0.2.0-law): level-specific legal skills from the Answer Guideline
# ---------------------------------------------------------------------------

def seed_law_framework(window_id=None):
    """Idempotently seed the law framework: levels, legal skills and level mappings."""
    from . import guideline

    version = BLCDPFrameworkVersion.query.filter_by(
        window_id=window_id,
        version=guideline.LAW_FRAMEWORK_VERSION,
    ).first()
    if version is not None and version.status == 'published':
        return version
    if version is None:
        version = BLCDPFrameworkVersion(
            window_id=window_id,
            version=guideline.LAW_FRAMEWORK_VERSION,
            title='LCDP Law Competency Framework',
            description=(
                'Level-specific legal skills aligned with the law discipline Answer Guideline '
                '(OBE, Bloom levels, IRAC/CREAC/argumentative answer structures).'
            ),
            status='draft',
        )
        db.session.add(version)
        db.session.flush()

    stages = {}
    for index, code in enumerate(guideline.LEVEL_PROFILE, start=1):
        profile = guideline.LEVEL_PROFILE[code]
        stage = BLCDPStage.query.filter_by(
            window_id=window_id, framework_version_id=version.id, code=code,
        ).first()
        if stage is None:
            stage = BLCDPStage(window_id=window_id, framework_version_id=version.id, code=code)
            db.session.add(stage)
        stage.name = profile['name']
        stage.description = profile['description']
        stage.sort_order = index
        db.session.flush()
        stages[code] = stage

    subcompetencies = {}
    for domain_index, (domain_code, domain_name, domain_description, skills) in enumerate(
        guideline.LAW_DOMAINS, start=1,
    ):
        domain = BLCDPDomain.query.filter_by(
            window_id=window_id, framework_version_id=version.id, code=domain_code,
        ).first()
        if domain is None:
            domain = BLCDPDomain(
                window_id=window_id, framework_version_id=version.id, code=domain_code, is_mvp=True,
            )
            db.session.add(domain)
        domain.name = domain_name
        domain.description = domain_description
        domain.sort_order = domain_index
        db.session.flush()
        for sub_index, (sub_code, sub_name, sub_description, _structure) in enumerate(skills, start=1):
            full_code = f'{domain_code}.{sub_code}'
            sub = BLCDPSubCompetency.query.filter_by(
                window_id=window_id, framework_version_id=version.id, code=full_code,
            ).first()
            if sub is None:
                sub = BLCDPSubCompetency(
                    window_id=window_id, framework_version_id=version.id, domain_id=domain.id, code=full_code,
                )
                db.session.add(sub)
            sub.name = sub_name
            sub.description = sub_description
            sub.sort_order = domain_index * 10 + sub_index
            db.session.flush()
            subcompetencies[full_code] = sub
            indicator_code = f'{full_code}.observable'
            if BLCDPIndicator.query.filter_by(
                window_id=window_id, framework_version_id=version.id, code=indicator_code,
            ).first() is None:
                db.session.add(BLCDPIndicator(
                    window_id=window_id, framework_version_id=version.id, subcompetency_id=sub.id,
                    code=indicator_code, observable_behavior=sub_description,
                    evidence_type='written_submission', sort_order=1,
                ))

    for stage_code, profile in guideline.LEVEL_PROFILE.items():
        stage = stages[stage_code]
        for skill_code, (emphasis, descriptor) in profile['skills'].items():
            sub = subcompetencies[skill_code]
            mapping = BLCDPStageMapping.query.filter_by(
                window_id=window_id, framework_version_id=version.id, stage_id=stage.id, subcompetency_id=sub.id,
            ).first()
            if mapping is None:
                mapping = BLCDPStageMapping(
                    window_id=window_id, framework_version_id=version.id, stage_id=stage.id, subcompetency_id=sub.id,
                )
                db.session.add(mapping)
            mapping.emphasis = emphasis
            mapping.stage_descriptor = descriptor

    version.status = 'published'
    version.published_at = datetime.utcnow()
    db.session.commit()
    return version


def ensure_structure_rubric(subcompetency, structure, window_id=None):
    """The approved guideline rubric for a skill answered in one structure; created when missing."""
    from . import guideline

    if structure not in guideline.STRUCTURES:
        structure = guideline.structure_for(subcompetency.code)
    code = f'rubric.{subcompetency.code}.{structure}'
    rubric = BLCDPRubric.query.filter_by(
        framework_version_id=subcompetency.framework_version_id,
        subcompetency_id=subcompetency.id,
        code=code,
        version='1.0',
    ).first()
    if rubric is not None:
        return rubric
    rubric = BLCDPRubric(
        window_id=window_id,
        framework_version_id=subcompetency.framework_version_id,
        subcompetency_id=subcompetency.id,
        code=code,
        title=f'{subcompetency.name} — {guideline.STRUCTURES[structure]["name"]}',
        version='1.0',
        status='approved',
    )
    db.session.add(rubric)
    db.session.flush()
    for sort_order, (criterion_code, title, description, maximum) in enumerate(
        guideline.rubric_for(structure), start=1,
    ):
        db.session.add(BLCDPRubricCriterion(
            rubric_id=rubric.id,
            code=criterion_code,
            title=title,
            description=description,
            max_score=maximum,
            sort_order=sort_order,
        ))
    db.session.flush()
    return rubric


def rubric_for_task(task, window_id=None):
    """The rubric a task is evaluated with: its guideline structure rubric, else the skill's default."""
    from . import guideline

    structure = getattr(task, 'answer_structure', None)
    sub = task.subcompetency
    if sub is not None and (structure or guideline.is_law_framework(
        BLCDPFrameworkVersion.query.get(task.framework_version_id),
    )):
        return ensure_structure_rubric(sub, structure or guideline.structure_for(sub.code), window_id)
    seed_phase_e_rubrics(window_id=window_id)
    return BLCDPRubric.query.filter(
        BLCDPRubric.subcompetency_id == task.subcompetency_id,
        BLCDPRubric.status == 'approved',
        BLCDPRubric.code == f'rubric.{sub.code}' if sub is not None else BLCDPRubric.id.isnot(None),
    ).first() or BLCDPRubric.query.filter_by(subcompetency_id=task.subcompetency_id, status='approved').first()
