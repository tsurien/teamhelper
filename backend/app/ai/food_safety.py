"""위험한 음식을 먹었다는 말은 AI가 놓치거나 멈춰도 규칙으로 찾아 경고한다 (FR-047)."""

from app.ai.errors import AiTimeoutError, AiUnavailableError
from app.ai.extraction import emergency
from app.ai.extraction.safety import examine
from app.ai.interfaces import RecordExtractor
from app.ai.schemas import (
    ExtractedHealthNote,
    KnowledgeQuestion,
    RecordContext,
    RecordExtraction,
)


class FoodSafeRecords:
    def __init__(self, delegate: RecordExtractor) -> None:
        self._delegate = delegate

    def extract(self, text: str, context: RecordContext) -> RecordExtraction:
        exam = examine(text, context.pet_name)
        if not exam.findings:
            return self._delegate.extract(text, context)
        try:
            result = self._delegate.extract(text, context)
        except (AiUnavailableError, AiTimeoutError):
            # 경고를 늦추지 않는다. 규칙으로 확인한 사실만 남긴다.
            result = emergency(exam, text, context).record
        if result.question is None or not result.question.ate:
            subject = exam.findings[0].subject
            result.question = KnowledgeQuestion(category="food", subject=subject, ate=True)
        eaten = [finding.subject for finding in exam.findings]
        result.more_eaten = [
            food
            for food in dict.fromkeys([*result.more_eaten, *eaten])
            if food != result.question.subject
        ]
        for finding in exam.findings:
            if finding.level == "actual" and not any(
                finding.subject in note.content for note in result.health_notes
            ):
                result.health_notes.append(
                    ExtractedHealthNote(note_type="other", content=f"{finding.subject} 섭취")
                )
        return result
