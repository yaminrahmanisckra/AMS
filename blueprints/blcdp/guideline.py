"""The law discipline's Answer Guideline (2nd edition), condensed for LCDP.

Source: "OBE curriculum answer-writing and legal analysis guideline", Law
Discipline, Khulna University (2nd edition, 13 May 2026). The guideline is
not sent to the AI whole; this module keeps the parts LCDP needs as data:

- Bloom's cognitive levels and their action verbs (section 2);
- the five answer structures and what each part must contain (section 3);
- presentation rules: references, case law, highlighting, visuals (section 4);
- the law framework (0.2.0-law): which skills each level tests, how deep
  (Bloom range) and in which answer structures.

Tests, plans, task evaluation and the AI tutor all read from here, so a
change to the guideline is made in one place.
"""

LAW_FRAMEWORK_VERSION = '0.2.0-law'

# ---------------------------------------------------------------------------
# Bloom's taxonomy (guideline section 2.1)
# ---------------------------------------------------------------------------

BLOOM_ORDER = ('remember', 'understand', 'apply', 'analyze', 'evaluate', 'create')

BLOOM = {
    'remember': {
        'verbs': ('Define', 'List', 'State', 'Recall', 'Name'),
        'meaning': 'recall a definition, principle, section or case name directly; no own analysis',
    },
    'understand': {
        'verbs': ('Explain', 'Describe', 'Outline', 'Discuss', 'Interpret'),
        'meaning': 'explain a legal concept, the purpose of a law or the ratio of a case in own words',
    },
    'apply': {
        'verbs': ('Apply', 'Demonstrate', 'Solve', 'Illustrate', 'Use'),
        'meaning': 'apply a rule to a hypothetical fact pattern and reach a reasoned solution',
    },
    'analyze': {
        'verbs': ('Analyze', 'Compare', 'Distinguish', 'Examine', 'Break down'),
        'meaning': 'break an issue into parts, compare laws or cases, find the reasons beneath the facts',
    },
    'evaluate': {
        'verbs': ('Evaluate', 'Critically examine', 'Judge', 'Argue', 'Assess'),
        'meaning': 'weigh strengths and weaknesses, take and defend a position, critique a judgment',
    },
    'create': {
        'verbs': ('Formulate', 'Propose', 'Design', 'Construct'),
        'meaning': 'propose a new solution, outline a reform or build an original legal argument',
    },
}


def bloom_rank(level):
    return BLOOM_ORDER.index(level) if level in BLOOM_ORDER else -1


# ---------------------------------------------------------------------------
# Answer structures (guideline section 3) and their rubrics
# ---------------------------------------------------------------------------
# Each part: (code, title, what a good answer does, common mistake, max score).

STRUCTURES = {
    'general': {
        'name': 'General descriptive structure',
        'section': '3.1.1',
        'use_for': 'Define / Explain / Discuss questions on theory, history or concepts',
        'parts': (
            ('definition', 'Introduction and definition',
             'Opens with a clear idea of the topic and an accepted definition where one exists.',
             'Starting without defining the topic.', 3),
            ('background', 'Background and significance',
             'Explains why the topic matters today and outlines the points the body will cover.',
             'Skipping why the topic matters.', 2),
            ('core', 'Core features or elements',
             'Sets out the main points with headings, numbering or focused paragraphs, each supported by reasons or references.',
             'One long block of text with no structure.', 6),
            ('illustration', 'Illustration, diagram or case',
             'Adds a real example, a flowchart/diagram, or a relevant case (title, facts in issue, decision, reasoning).',
             'Abstract points with no example or authority.', 3),
            ('conclusion', 'Conclusion',
             'Ends with a 2-3 line summary that adds no new material.',
             'Bringing new points into the conclusion.', 2),
            ('presentation', 'Presentation',
             'Uses headings, points, spacing and highlighted key terms; clean and readable.',
             'Wall of text, no highlighting.', 2),
        ),
    },
    'statute_case': {
        'name': 'Statute and case-law descriptive structure',
        'section': '3.1.2',
        'use_for': 'Explain / Describe questions that need sections, articles and precedents',
        'parts': (
            ('definition', 'Introduction and definition',
             'Gives a clear definition of the legal term, from the statute or a jurist.',
             'No definition, or a vague one.', 2),
            ('provision', 'Relevant provision',
             'States the exact section, sub-section or constitutional article and what it says.',
             'Naming the law without the section or article.', 4),
            ('case_support', 'Case-law support',
             'Cites 1-2 key cases as "Party A v Party B" and states the part that supports the point (holding/ratio).',
             'Only the case name, or retelling the whole story.', 4),
            ('explanation', 'Explanation and purpose',
             'Explains in own words why the provision exists (legislative intent) and how far it reaches.',
             'Memorised text with no understanding of purpose.', 4),
            ('conclusion', 'Conclusion',
             'Summarises in 2-3 lines; nothing new.',
             'New material in the conclusion.', 2),
            ('presentation', 'Presentation and references',
             'Highlights sections and case names (underline/italics), uses headings and points.',
             'References buried in text, not highlighted.', 2),
        ),
    },
    'irac': {
        'name': 'IRAC (Issue, Rule, Application, Conclusion)',
        'section': '3.2.1',
        'use_for': 'Problem questions: Apply / Solve / Analyze a fact pattern',
        'parts': (
            ('issue', 'Issue',
             'States the precise legal question, usually beginning "Whether...", joining the facts and the law.',
             'A vague topic instead of a precise question.', 4),
            ('rule', 'Rule',
             'States the relevant law objectively: section, principle, its elements and exceptions, with authority.',
             'Mixing fact analysis or opinion into the rule.', 4),
            ('application', 'Application / analysis',
             'Matches each element of the rule to the given facts, linking them with "because".',
             'Retelling the facts of the question instead of applying the rule.', 8),
            ('conclusion', 'Conclusion',
             'Gives a short, definite answer that follows from the analysis; no new analysis.',
             'No clear answer, or new analysis at the end.', 2),
            ('authority', 'Authority and presentation',
             'Cites cases correctly ("Party A v Party B": brief facts, issue, holding, ratio), highlights sections, uses a flowchart where it helps.',
             'Case names without their principle, or no authority at all.', 4),
        ),
    },
    'creac': {
        'name': 'CREAC (Conclusion, Rule, Explanation, Application, Conclusion)',
        'section': '3.2.2',
        'use_for': 'Evaluate / Assess questions and memo-style answers that state the position first',
        'parts': (
            ('conclusion_first', 'Opening conclusion',
             'States the answer or legal position at the start.',
             'Hiding the position until the end.', 2),
            ('rule', 'Rule',
             'States the governing principle or elements.',
             'Listing law with no link to the question.', 4),
            ('explanation', 'Explanation',
             'Explains how precedents and commentary have defined the rule (what makes CREAC different from IRAC).',
             'Skipping the explanation of the rule through precedent.', 4),
            ('application', 'Application',
             'Applies the explained rule to the facts with reasons.',
             'Retelling facts without applying the rule.', 6),
            ('conclusion_final', 'Closing conclusion',
             'Confirms the opening conclusion in brief.',
             'A conclusion that contradicts the opening.', 2),
            ('authority', 'Authority and presentation',
             'Cites cases and sections correctly and highlights them.',
             'Unsupported claims.', 2),
        ),
    },
    'argumentative': {
        'name': 'Argumentative / critical essay structure',
        'section': '3.2.3',
        'use_for': 'Critically analyze / Do you agree / Is it justified questions',
        'parts': (
            ('thesis', 'Introduction and thesis',
             'Identifies the legal question and states a debatable claim with the main reasons for it.',
             'A statement of fact instead of an arguable thesis.', 4),
            ('framework', 'Legal rule / framework',
             'Sets out the premise: constitutional articles, statutory sections and leading cases.',
             'Argument with no legal premise.', 4),
            ('analysis', 'Analysis',
             'Applies the framework to the problem, linking with "since", "because", "consequently"; every claim backed by authority.',
             'Emotional or unsupported claims (logical fallacies).', 6),
            ('counter', 'Counter-argument and rebuttal',
             'Fairly concedes the strongest opposing argument, then rebuts it with legal reasons.',
             'Ignoring or misrepresenting the other side.', 4),
            ('conclusion', 'Conclusion',
             'Reaffirms the thesis and says why the position matters or how it solves the problem.',
             'A conclusion that only repeats the introduction.', 2),
            ('presentation', 'Presentation',
             'Clear headings, highlighted authorities, an argument map where it helps.',
             'Unstructured text.', 2),
        ),
    },
}

STRUCTURE_CODES = tuple(STRUCTURES)

PRESENTATION_RULES = (
    'Choose the structure from the action verb (Bloom level) of the question.',
    'Ideal answer = right structure + right visual, formatting and references.',
    'Cite cases as "Party A v Party B" (underlined by hand, italic when typed) and give only 1-2 lines of facts, the issue, the holding and the ratio decidendi.',
    'Highlight sections, sub-sections and articles so the examiner sees the provision at once.',
    'Use headings, bullet points or numbering, not one long block of text.',
    'Use a flowchart, table, timeline or decision tree where a process, a multi-step test or a comparison is involved.',
    'Quote jurists (e.g. Salmond, Austin, HLA Hart) in quotation marks where a definition needs authority.',
    'Plan before writing: what is asked, which provision, which cases and examples.',
    'Avoid logical fallacies; say why "yes" or "no" with legal and policy reasons (legislative intent, public interest).',
)


def rubric_for(structure):
    """Rubric criteria for an answer structure: [(code, title, description, max_score)]."""
    spec = STRUCTURES.get(structure) or STRUCTURES['general']
    return [
        (code, title, f'{good} Common mistake: {mistake}', maximum)
        for code, title, good, mistake, maximum in spec['parts']
    ]


def checklist(structure):
    """Student-facing 'what a good answer contains' list for a structure."""
    spec = STRUCTURES.get(structure) or STRUCTURES['general']
    return [(title, good) for _code, title, good, _mistake, _maximum in spec['parts']]


# ---------------------------------------------------------------------------
# The law framework (0.2.0-law)
# ---------------------------------------------------------------------------
# (domain code, name, description, [(skill code, name, description, default structure)])

LAW_DOMAINS = (
    ('reading', 'Reading and Comprehension',
     'Understands, summarises and evaluates legal and general texts.', (
         ('main_ideas', 'Main ideas and supporting details',
          'Identifies the central claim of a passage, judgment extract or provision and the evidence for it.', 'general'),
         ('inference', 'Inference and interpretation',
          'Draws conclusions that the text supports, including the meaning of a provision or holding.', 'general'),
         ('source_evaluation', 'Source evaluation',
          'Judges the relevance, authority and limits of a source, including binding vs persuasive authority.', 'general'),
     )),
    ('reasoning', 'Logical Reasoning',
     'Uses deductive and inductive logic and spots faulty reasoning.', (
         ('deductive', 'Deductive reasoning',
          'Checks whether a conclusion follows from a rule and facts (syllogism).', 'general'),
         ('inductive', 'Inductive reasoning',
          'Judges whether examples or cases support a general principle.', 'general'),
         ('fallacy_detection', 'Fallacy detection',
          'Identifies unsupported assumptions and logical fallacies in an argument.', 'general'),
     )),
    ('writing', 'Writing and Argumentation',
     'Writes clear, organised, evidence-based academic and legal prose.', (
         ('argument_structure', 'Argument structure',
          'Organises claim, reasons and evidence into a connected argument.', 'argumentative'),
         ('academic_writing', 'Academic writing',
          'Writes clearly and formally with correct grammar, headings and referencing.', 'general'),
         ('counterargument', 'Counter-argument and rebuttal',
          'Concedes the strongest opposing view fairly and rebuts it with reasons.', 'argumentative'),
     )),
    ('research', 'Legal Research',
     'Finds, verifies and cites legal sources.', (
         ('source_verification', 'Source verification',
          'Checks the authority, currency and accuracy of statutes, cases and commentary.', 'statute_case'),
         ('citation', 'Citation and referencing',
          'Records statutes, cases and scholars consistently and traceably.', 'statute_case'),
     )),
    ('legal_knowledge', 'Legal Knowledge and Understanding',
     'Knows and explains legal concepts and provisions.', (
         ('legal_concepts', 'Legal concepts',
          'Defines and explains legal concepts and theories in own words.', 'general'),
         ('statutory_provisions', 'Statutory and constitutional provisions',
          'Identifies the exact section or article and explains what it provides and why.', 'statute_case'),
     )),
    ('problem_solving', 'Legal Problem Solving',
     'Solves fact-based legal problems in IRAC form.', (
         ('issue_spotting', 'Issue spotting',
          'Frames the precise legal issue(s) raised by a fact pattern ("Whether...").', 'irac'),
         ('rule_statement', 'Rule statement',
          'States the governing rule, its elements and exceptions objectively, with authority.', 'irac'),
         ('application', 'Application of law to facts',
          'Matches each element of the rule to the facts with reasons ("because"), without retelling the facts.', 'irac'),
     )),
    ('case_law', 'Case Law',
     'Reads, cites and uses judicial precedent.', (
         ('case_citation', 'Case citation and summary',
          'Cites a case as "Party A v Party B" with brief facts, issue and holding.', 'statute_case'),
         ('ratio_extraction', 'Ratio decidendi',
          'Extracts the ratio of a judgment and distinguishes it from obiter.', 'statute_case'),
     )),
    ('critical_analysis', 'Critical Legal Analysis',
     'Evaluates law and argues a position at an advanced level.', (
         ('thesis_and_rebuttal', 'Critical argument',
          'Builds a debatable thesis, supports it with authority, and answers the strongest counter-argument.', 'argumentative'),
         ('policy_and_jurisprudence', 'Policy and jurisprudence',
          'Uses legislative intent, public policy and schools of jurisprudence (natural law, positivism) to evaluate law.', 'argumentative'),
         ('creac_reasoning', 'CREAC reasoning',
          'States a position first and explains the rule through precedent before applying it.', 'creac'),
     )),
    ('answer_craft', 'Answer Craft',
     'Chooses the right structure and presents the answer well.', (
         ('structure_selection', 'Structure selection',
          'Reads the action verb and chooses the matching answer structure.', 'general'),
         ('visual_presentation', 'Visual presentation',
          'Uses headings, highlighting, flowcharts, tables or timelines where they help the reader.', 'general'),
     )),
)

SKILLS = {
    f'{domain}.{code}': {'name': name, 'description': description, 'structure': structure, 'domain': domain}
    for domain, _dname, _ddesc, skills in LAW_DOMAINS
    for code, name, description, structure in skills
}

# Each level: Bloom range, the structures its answers use, and its skills
# with (emphasis, what is expected at this level).
LEVEL_PROFILE = {
    'pre_law': {
        'name': 'Pre-Law Aptitude and Readiness',
        'description': 'Readiness for legal study. Needs no prior legal knowledge: questions use everyday situations and short passages.',
        'bloom': ('remember', 'understand', 'apply'),
        'structures': ('general',),
        'skills': {
            'reading.main_ideas': ('core', 'Finds the main claim and support in a short passage about rules or rights.'),
            'reading.inference': ('core', 'Draws a supported conclusion from a short text.'),
            'reasoning.deductive': ('core', 'Applies a stated everyday rule to simple facts to reach a valid conclusion.'),
            'reasoning.inductive': ('supporting', 'Judges whether a few examples support a general statement.'),
            'reasoning.fallacy_detection': ('supporting', 'Spots an obvious unsupported assumption.'),
            'writing.argument_structure': ('core', 'Writes a short paragraph with a claim and two reasons.'),
            'writing.academic_writing': ('supporting', 'Writes clear, formal sentences with an introduction and conclusion.'),
            'legal_knowledge.legal_concepts': ('supporting', 'Explains in plain words what a rule, a right or a duty is, using an everyday example.'),
        },
    },
    'foundation': {
        'name': 'Foundation Legal Competency',
        'description': 'First legal skills: defining and explaining concepts and provisions, and solving simple problems in IRAC.',
        'bloom': ('understand', 'apply'),
        'structures': ('general', 'statute_case', 'irac'),
        'skills': {
            'reading.inference': ('supporting', 'Interprets the meaning of a short provision or judgment extract.'),
            'reasoning.deductive': ('supporting', 'Builds a legal syllogism: rule, facts, conclusion.'),
            'writing.argument_structure': ('supporting', 'Organises claim, reasons and authority in a short legal argument.'),
            'writing.academic_writing': ('supporting', 'Writes in the general descriptive structure with clear headings.'),
            'legal_knowledge.legal_concepts': ('core', 'Defines and explains a basic legal concept with an accepted definition.'),
            'legal_knowledge.statutory_provisions': ('core', 'Identifies the correct section/article for a basic legal point and explains it.'),
            'problem_solving.issue_spotting': ('core', 'Frames the main issue in a simple fact pattern as a "Whether..." question.'),
            'problem_solving.rule_statement': ('core', 'States the rule and its elements without mixing in the facts.'),
            'answer_craft.structure_selection': ('supporting', 'Matches an action verb to the right answer structure.'),
        },
    },
    'intermediate': {
        'name': 'Intermediate Legal Competency',
        'description': 'Independent legal analysis: full IRAC answers, statute and case-law answers, and use of precedent.',
        'bloom': ('apply', 'analyze'),
        'structures': ('general', 'statute_case', 'irac'),
        'skills': {
            'reasoning.fallacy_detection': ('supporting', 'Identifies the flaw in a legal argument.'),
            'writing.counterargument': ('supporting', 'States and answers the other side of a legal question.'),
            'research.citation': ('supporting', 'Cites statutes and cases correctly and consistently.'),
            'legal_knowledge.statutory_provisions': ('core', 'Explains a provision, its purpose and its limits with case support.'),
            'problem_solving.issue_spotting': ('core', 'Finds every issue in a multi-issue fact pattern.'),
            'problem_solving.application': ('core', 'Applies each element to the facts with reasons, without retelling the facts.'),
            'case_law.case_citation': ('core', 'Summarises a case in the guideline format: parties, brief facts, issue, holding.'),
            'case_law.ratio_extraction': ('core', 'Extracts the ratio decidendi and uses it on new facts.'),
            'answer_craft.visual_presentation': ('supporting', 'Adds a flowchart or comparison table where a process or contrast is involved.'),
        },
    },
    'advanced': {
        'name': 'Advanced Legal Competency',
        'description': 'Professional-level analysis: CREAC and critical argument, evaluation of law and policy, and research quality.',
        'bloom': ('analyze', 'evaluate', 'create'),
        'structures': ('general', 'statute_case', 'creac', 'argumentative'),
        'skills': {
            'reading.source_evaluation': ('supporting', 'Weighs binding against persuasive authority and the limits of a source.'),
            'research.source_verification': ('supporting', 'Checks whether a law or precedent is current and authoritative.'),
            'writing.counterargument': ('supporting', 'Concedes and rebuts the strongest opposing legal argument.'),
            'problem_solving.application': ('core', 'Applies explained rules to complex facts in CREAC form.'),
            'case_law.ratio_extraction': ('core', 'Distinguishes or follows precedent on new facts.'),
            'critical_analysis.creac_reasoning': ('core', 'States a position first and explains the rule through precedent before applying it.'),
            'critical_analysis.thesis_and_rebuttal': ('core', 'Builds and defends a debatable thesis with authority and rebuttal.'),
            'critical_analysis.policy_and_jurisprudence': ('core', 'Evaluates a law through legislative intent, policy and jurisprudence and proposes reform.'),
            'answer_craft.visual_presentation': ('supporting', 'Uses an argument map, timeline or comparison table to support analysis.'),
        },
    },
}


def structure_for(skill_code, stage_code=None):
    """The answer structure a skill uses at a level (its default, if the level allows it)."""
    default = SKILLS.get(skill_code, {}).get('structure', 'general')
    profile = LEVEL_PROFILE.get(stage_code)
    if profile is None or default in profile['structures']:
        return default
    if default == 'irac' and 'creac' in profile['structures']:
        return 'creac'
    if default == 'argumentative' and 'general' in profile['structures']:
        return 'general'
    return profile['structures'][0]


def target_bloom(stage_code):
    """The highest Bloom level a level's written items aim at."""
    profile = LEVEL_PROFILE.get(stage_code)
    return profile['bloom'][-1] if profile else 'apply'


def is_law_framework(framework_version):
    return getattr(framework_version, 'version', framework_version) == LAW_FRAMEWORK_VERSION


# ---------------------------------------------------------------------------
# Prompt text
# ---------------------------------------------------------------------------

def structure_text(structure):
    spec = STRUCTURES.get(structure) or STRUCTURES['general']
    parts = '; '.join(
        f'{title}: {good} (avoid: {mistake.rstrip(".")})'
        for _code, title, good, mistake, _maximum in spec['parts']
    )
    return f'{spec["name"]} [guideline {spec["section"]}] — {parts}.'


def brief(structure=None, stage=None):
    """A short guideline summary for an AI prompt."""
    lines = ['Follow the law discipline Answer Guideline (OBE).']
    profile = LEVEL_PROFILE.get(stage)
    if profile:
        lines.append(
            f'Level {profile["name"]}: Bloom levels {", ".join(profile["bloom"])}; '
            f'answer structures {", ".join(STRUCTURES[s]["name"] for s in profile["structures"])}.'
        )
        lines.append('Bloom verbs: ' + '; '.join(
            f'{level}: {", ".join(BLOOM[level]["verbs"])}' for level in profile['bloom']
        ) + '.')
    structures = [structure] if structure else (profile['structures'] if profile else ())
    for code in structures:
        if code in STRUCTURES:
            lines.append(structure_text(code))
    lines.append('Presentation: ' + ' '.join(PRESENTATION_RULES[2:6]))
    return '\n'.join(lines)
