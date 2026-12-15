export const SKILL_LABEL: Record<string, string> = {
  "ai-foundations": "AI Foundations",
  "pm-foundations": "Foundations", "pm-planning": "Planning", "pm-control": "Control", "pm-risk": "Risk",
  "pm-agile": "Agile", "pm-people": "People", "pm-program": "Program", "pm-portfolio": "Portfolio",
  pytorch: "PyTorch", "classical-ml": "Classical ML", rag: "RAG", "vector-db": "Vector DB",
  "llm-finetuning": "Fine-tuning", mlops: "MLOps", "llm-evals": "Evals", "math-foundations": "Math",
};
export const skillLabel = (slug: string) => SKILL_LABEL[slug] ?? slug;

/** A thinking/writing exercise (no code to run): answers are typed straight into the submission box, no files needed. */
export const isWrittenExercise = (spec: { steps: { commands: string[] }[]; project_layout: string[] }) =>
  spec.steps.every((s) => s.commands.length === 0) && spec.project_layout.every((f) => /\.(md|txt)$/i.test(f));
