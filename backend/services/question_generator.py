import json
import logging
import os
import time
from typing import Optional, List

try:
    from groq import Groq
except ImportError:
    pass

from schemas.question_generation import TopicGenerationRequest, CurriculumPlanSchema
from services.web_research import web_researcher
from core.config import settings
from core.llm import LLMMissingApiKeyError, LLMAuthenticationError, LLMRateLimitError, LLMAPIError

logger = logging.getLogger(__name__)

# Priority list of high-speed, high-reasoning models on Groq
CANDIDATE_MODELS: List[str] = [
    os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
    os.environ.get("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b"),
    "qwen/qwen3.8-27b",
    "qwen/qwen3.6-27b",
    "groq/compound-mini",
]


class QuestionGenerator:
    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.environ.get("GROQ_API_KEY")
        self.client = None
        # TESTING=true makes every AI-backed capability deterministic and offline
        # (LLM evaluation, Whisper STT, and now question synthesis) so the demo
        # and test suite never depend on network access or a live API key.
        self.offline = os.environ.get("TESTING", "").lower() == "true"
        if self.api_key and not self.offline:
            try:
                self.client = Groq(
                    api_key=self.api_key,
                    timeout=settings.GROQ_TIMEOUT_SECONDS,
                    max_retries=settings.GROQ_MAX_RETRIES,
                )
            except Exception as e:
                logger.error(f"Failed to initialize Groq client in QuestionGenerator: {e}")

    def _generate_offline_curriculum(self, request: TopicGenerationRequest) -> CurriculumPlanSchema:
        """Deterministic, dependency-free curriculum used for demos and tests."""
        topics = [t.strip() for t in (request.topics or []) if str(t).strip()]
        if not topics:
            topics = ["Core Fundamentals"]

        templates = [
            ("What is {topic}?", "understand {topic} at a conceptual level"),
            ("Give one example of {topic}.", "name a concrete example of {topic}"),
            ("When would you use {topic}?", "recognise a practical use case for {topic}"),
            ("What is a common mistake with {topic}?", "identify a common pitfall in {topic}"),
        ]

        questions = []
        idx = 0
        for round_topic in topics:
            for template, signal in templates:
                if len(questions) >= 4:
                    break
                idx += 1
                questions.append(
                    {
                        "id": f"q{idx}",
                        "text": template.format(topic=round_topic),
                        "competency_tag": round_topic[:80],
                        "difficulty": 1,
                        "expected_signals": (
                            f"Candidate can answer concisely (a single word or short phrase is valid) and can {signal}. "
                            "Concise or one-word answers are completely acceptable."
                        ),
                        "rubric_criteria": {
                            "technical_depth": {
                                "weight": 0.5,
                                "scale": 5,
                                "description": f"Understanding of {round_topic}.",
                            },
                            "communication": {
                                "weight": 0.5,
                                "scale": 5,
                                "description": "Clear, concise explanation.",
                            },
                        },
                        "notes": "Offline demo question; single-word answers are valid.",
                    }
                )

        logger.info(
            "Generated %s offline questions for role '%s' (TESTING=true)",
            len(questions),
            request.role_title,
        )
        return CurriculumPlanSchema(questions=questions)

    def generate_curriculum(self, request: TopicGenerationRequest) -> CurriculumPlanSchema:
        if self.offline:
            return self._generate_offline_curriculum(request)

        if not self.api_key or not self.client:
            raise LLMMissingApiKeyError("GROQ_API_KEY is missing or invalid.")

        # Optional grounding context from contemporary technical trends. This is
        # best-effort enrichment; a lookup failure must never fail generation.
        try:
            grounding_context = web_researcher.fetch_contemporary_scenarios(
                request.role_title, request.topics
            )
        except Exception as research_err:
            logger.debug("Web research unavailable, continuing without grounding: %s", research_err)
            grounding_context = ""

        # Inject the grounding context into the prompt (it was previously computed
        # and silently discarded, so research never influenced generation).
        grounding_section = (
            f"\nIndustry Context (use only as background flavour, keep questions fundamental):\n{grounding_context}\n"
            if grounding_context
            else ""
        )

        num_questions = 4
        topics_str = ", ".join(request.topics) if request.topics else "General Software Engineering"

        system_prompt = f"""You are an encouraging, friendly technical interviewer and curriculum designer.
Your task is to generate {num_questions} to 5 short, very easy introductory interview questions for a '{request.role_title}' role.
{grounding_section}
Seniority Level: {request.seniority_level}
Topics to focus on: {topics_str}

CRITICAL RULES:
1. SHORT QUESTIONS: Every question MUST be very short — approximately ONE concise sentence (~ 6 to 15 words). NEVER generate long paragraphs, complex setups, or multi-sentence scenario descriptions.
2. TOO EASY / FUNDAMENTAL: Keep questions extremely simple, beginner-friendly, and straightforward (e.g., "What is HTML?", "What is CSS used for?", "What is a variable in programming?", "Give one example of an interpreted language.", "Give one example of a compiled language.").
3. ONE-WORD ANSWERS ALLOWED: Formulate questions such that candidate answers can be a single word or brief phrase (e.g. "Python", "styling", "markup", "container").
4. Expected Signals: In 'expected_signals', explicitly state that concise or single-word answers are completely valid and acceptable.
5. Context: Topics to cover: {topics_str}. Job Description context (if any): {request.job_description or 'N/A'}.
6. Generate at least 4 distinct questions in the 'questions' list (id 'q1', 'q2', 'q3', 'q4').
7. Format the output strictly as a JSON object matching CurriculumPlanSchema.
    
JSON Schema:
{{
  "questions": [
    {{
      "id": "q1",
      "text": "What is HTML?",
      "competency_tag": "Web Fundamentals",
      "difficulty": 1,
      "expected_signals": "Candidate can answer in one word or a short phrase (e.g. markup, structure, webpages).",
      "rubric_criteria": {{
        "web_basics": {{
           "weight": 0.5,
           "scale": 5,
           "description": "Understanding of basic web building blocks."
        }}
      }},
      "notes": "Single-word answers are completely valid."
    }},
    {{
      "id": "q2",
      "text": "Give one example of an interpreted programming language.",
      "competency_tag": "Programming Languages",
      "difficulty": 1,
      "expected_signals": "Candidate can answer with a single language name (e.g. Python, JavaScript, Ruby).",
      "rubric_criteria": {{
        "language_concepts": {{
           "weight": 0.5,
           "scale": 5,
           "description": "Familiarity with interpreted vs compiled languages."
        }}
      }},
      "notes": "Single-word answers are completely valid."
    }}
  ]
}}
Output only valid JSON without markdown fences.
"""

        # Deduplicate candidate models while preserving priority order
        unique_models = []
        for m in CANDIDATE_MODELS:
            if m and m not in unique_models:
                unique_models.append(m)

        last_error = None
        has_rate_limit = False

        for model in unique_models:
            try:
                logger.info(f"Synthesizing curriculum questions using model: {model}")
                t0 = time.time()
                response = self.client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": "Generate the curriculum JSON now."}
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.3,
                    max_tokens=1800,
                )

                raw_json = response.choices[0].message.content or "{}"
                clean_json = raw_json.strip()
                if clean_json.startswith("```"):
                    lines = clean_json.splitlines()
                    if lines and lines[0].startswith("```"):
                        lines = lines[1:]
                    if lines and lines[-1].startswith("```"):
                        lines = lines[:-1]
                    clean_json = "\n".join(lines).strip()

                data = json.loads(clean_json)
                elapsed = time.time() - t0
                logger.info(f"Successfully synthesized questions with {model} in {elapsed:.2f}s")
                return CurriculumPlanSchema(**data)

            except Exception as e:
                err_str = str(e).lower()
                last_error = e

                # 401 Unauthorized should fail immediately
                if "authentication" in err_str or "unauthorized" in err_str or "401" in err_str or "invalid api key" in err_str:
                    raise LLMAuthenticationError(f"Groq API authentication failed: {e}") from e

                # Track rate limits
                if "rate limit" in err_str or "429" in err_str:
                    has_rate_limit = True
                    logger.warning(f"Rate limit for model {model}: {e}. Trying next available candidate...")
                    continue

                # 404 Model not found: switch to next model immediately with zero wait
                if "404" in err_str or "model_not_found" in err_str or "does not exist" in err_str:
                    logger.warning(f"Model {model} is not available on this key (404). Falling back immediately...")
                    continue

                # For other errors (e.g. transient network or parse error), log and try fallback model
                logger.warning(f"Error generating questions with {model}: {e}. Attempting fallback...")
                continue

        if has_rate_limit:
            raise LLMRateLimitError(f"Groq API rate limit exceeded across all candidate models: {last_error}") from last_error

        raise LLMAPIError(f"Failed to generate questions after trying models {unique_models}: {last_error}") from last_error


question_generator = QuestionGenerator()
