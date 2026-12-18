# BLCDP Phase A: Competency Framework Foundation

## Status

This is a proposed MVP framework. It requires academic, psychometric, legal and technical validation before consequential use.

## Scope

Phase A establishes the versioned academic structures needed before assessment delivery:

- Four educational stages
- Four initial competency domains
- Sub-competencies
- Observable performance indicators
- Stage mappings
- Framework publication status
- Operational-window and migration scaffolding

## Educational stages

1. Pre-Law Aptitude and Readiness
2. Foundation Legal Competency
3. Intermediate Legal Competency
4. Advanced Legal Competency

Students may enter at any stage. Completing earlier stages is not a prerequisite.

## Initial MVP domains

1. Reading and Comprehension
2. Writing and Argumentation
3. Cognitive and Logical Reasoning
4. Information Management and Research Fundamentals

These domains provide varied assessment and submission types while limiting the controlled-pilot scope.

## Sub-competencies

### Reading and Comprehension

- Main ideas and supporting details
- Inference and interpretation
- Source evaluation

### Writing and Argumentation

- Argument structure
- Academic writing
- Counterargument and rebuttal

### Cognitive and Logical Reasoning

- Deductive reasoning
- Inductive reasoning
- Argument evaluation

### Information Management and Research Fundamentals

- Search and discovery
- Source verification
- Citation and traceability

## Measurement principle

An indicator must describe observable behavior and identify an evidence type. Phase A does not reduce the framework to one aggregate score.

## Phase A governance

Framework changes must be:

- Versioned
- Traceable to an approving authority
- Effective only after publication
- Kept separate from earlier published versions
- Reviewed for stage suitability, fairness and accessibility

## Mandatory decisions before Phase B

- Pilot cohort and educational stage
- Bangla, English or bilingual instrument format
- Cohort and individual teacher supervision model
- Independent or institution-mediated student enrolment
- Evidence retention and deletion periods
- Responsible academic owner for framework approval
- Rubric and task approval authority

## Phase A exit criteria

- Framework tables are migrated.
- A published version contains all four MVP domains.
- Every MVP sub-competency has an observable indicator.
- Every sub-competency is mapped to all four stages.
- The framework view renders for authenticated users.
- Seed and migration behaviour is idempotent.

## Teacher task assignment

Teachers can assign an approved development task to one student or to all linked student accounts in a student-management batch from **BLCDP Teacher Dashboard → Assign task**. A due date is optional. Assigned tasks appear on each student's BLCDP dashboard and task list; active duplicate assignments are not created.

## Teacher-assigned diagnostic workflow

Teachers can assign either a shared published diagnostic or queue individually generated AI diagnostics for one student, several selected students, or a student-management batch. For AI tests, the teacher selects an educational stage; its stage-specific competency descriptors guide question complexity and expectations. Drafts are generated one student at a time from the provider saved in **Admin → AI Settings**. The teacher reviews each test and approves it before the assigned student can access it. Failed generations can be retried from the teacher dashboard.

After submission, the teacher opens the student's result and generates an AI task plan based on the provisional development priorities. Each student receives separate draft tasks, which remain private and unavailable until the teacher reviews and approves the plan. Approval publishes those tasks and creates the student's assignments. Existing shared library tasks remain available for manual assignment. Assessment and competency results remain provisional development evidence, not high-stakes judgments.

During an assigned test, answers autosave and the teacher can monitor the saved responses and completion progress. The teacher chooses whether copy/paste is allowed for each assignment; browser controls are a deterrent, not a guarantee. Reported paste events are review signals, not proof of AI use. Focus/tab tracking is not enabled, and the platform does not claim to reliably detect AI use.

# BLCDP Phase B: Diagnostic Assessment Prototype

## Status

This phase provides one initial diagnostic for the four MVP domains. It is not a validated psychometric instrument or national benchmark.

## Assessment model

- Versioned assessment and item definitions
- Multiple-choice and short-text item support
- Student attempts and response records
- Traceable item-to-sub-competency evidence
- Provisional competency profiles
- Development-priority summaries

## Scoring behavior

Multiple-choice items receive deterministic objective scores.

Short-text responses are retained but marked `needs_review`. They do not receive an unsupported automated score.

The reporting interface describes objective evidence as developing or demonstrated only for scored items. Missing or written evidence is not interpreted as demonstrated mastery.

## Phase B exit criteria

- The assessment contains one item for every initial MVP sub-competency.
- An authenticated student can start or continue an attempt.
- Required responses are enforced before submission.
- A submitted attempt preserves all responses and evidence.
- Objective answers use the item and scoring version.
- Short-text responses remain pending human review.
- The report links results to sub-competencies and development priorities.
