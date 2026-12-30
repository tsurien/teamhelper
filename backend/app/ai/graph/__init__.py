"""LangGraph로 보호자의 글에서 기록을 뽑는다.

    분류 → (기록 | 일정 | 질문 | 찾기 가운데 필요한 갈래만 동시에) → 합치기 → 위험 음식 확인

- 돌려주는 형식은 한 번에 뽑는 방식과 같다(RecordExtraction). 저장, 자료 검색, 답변은 서버가 한다.
- 한 갈래라도 실패하면 일부만 저장하지 않고 전체를 실패로 돌린다. 위험 음식 경고만은 규칙으로 살린다.
- 보호자의 글이 밖으로 나가지 않게 LangSmith 추적을 끈다. 대화 상태도 그래프에 저장하지 않는다.
"""

import operator
from collections.abc import Callable
from typing import Annotated, Any, Literal, Protocol, TypedDict, TypeVar

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from pydantic import BaseModel

from app.ai import guard
from app.ai.errors import AiFormatError, AiTimeoutError, AiUnavailableError
from app.ai.food_safety import check_food
from app.ai.graph import steps
from app.ai.openai_client import text_part
from app.ai.schemas import RecordContext, RecordExtraction

T = TypeVar("T", bound=BaseModel)
Branch = Literal["record", "schedule", "question", "search"]
BRANCHES: tuple[Branch, ...] = ("record", "schedule", "question", "search")


class Client(Protocol):
    def ask(
        self, purpose: str, instructions: str, content: list[dict[str, str]], answer: type[T]
    ) -> T: ...


class State(TypedDict, total=False):
    text: str
    context: RecordContext
    plan: steps.Plan
    parts: Annotated[list[BaseModel], operator.add]  # 동시에 끝난 갈래의 결과를 모은다.
    errors: Annotated[list[Exception], operator.add]
    result: RecordExtraction | None


class GraphRecordExtractor:
    def __init__(self, client: Client) -> None:
        self._client = client
        graph = StateGraph(State)
        graph.add_node("classify", self._classify)
        for name in BRANCHES:
            graph.add_node(name, self._branch(name))
            graph.add_edge(name, "merge")
        graph.add_node("merge", _merge)
        graph.add_node("food_safety", _food_safety)
        graph.add_edge(START, "classify")
        graph.add_conditional_edges("classify", _route, [*BRANCHES, "merge"])
        graph.add_edge("merge", "food_safety")
        graph.add_edge("food_safety", END)
        self.graph = graph.compile()

    def extract(self, text: str, context: RecordContext) -> RecordExtraction:
        with tracing_context(enabled=False):
            state = self.graph.invoke({"text": text, "context": context})
        if state["result"] is None:
            raise state["errors"][0]
        return state["result"]

    def _ask(self, state: State, purpose: str, instructions: str, answer: type[T]) -> T:
        context = guard.data_block(**state["context"].model_dump(mode="json"))
        prompt = f"context: {context}\n{guard.user_block(state['text'])}"
        content = [text_part(prompt)]
        try:
            return self._client.ask(purpose, instructions, content, answer)
        except AiFormatError:  # 형식만 틀린 답은 바로 한 번만 다시 묻는다.
            return self._client.ask(purpose, instructions, content, answer)

    def _classify(self, state: State) -> dict[str, Any]:
        try:
            return {"plan": self._ask(state, "graph_classify", steps.CLASSIFY, steps.Plan)}
        except (AiUnavailableError, AiTimeoutError) as error:
            return {"errors": [error]}

    def _branch(self, name: Branch) -> Callable[[State], dict[str, Any]]:
        instructions, answer = steps.BRANCHES[name]

        def run(state: State) -> dict[str, Any]:
            try:
                return {"parts": [self._ask(state, f"graph_{name}", instructions, answer)]}
            except (AiUnavailableError, AiTimeoutError) as error:
                return {"errors": [error]}

        return run


def _route(state: State) -> list[str]:
    plan = state.get("plan")
    chosen = [name for name in BRANCHES if plan and name in plan.branches]
    return chosen or ["merge"]


def _merge(state: State) -> dict[str, Any]:
    if state.get("errors"):
        return {"result": None}
    plan, fields = state["plan"], {}
    for part in state.get("parts", []):
        fields |= {name: getattr(part, name) for name in type(part).model_fields}
    return {
        "result": RecordExtraction(
            **fields,
            others_pets=plan.others_pets,
            asks_medical_advice=plan.asks_medical_advice,
            answers_open_question=plan.answers_open_question,
            answer_date=plan.answer_date,
            updates=plan.updates,
            removes=plan.removes,
            choices=plan.choices,
            confirms=plan.confirms,
        )
    }


def _food_safety(state: State) -> dict[str, Any]:
    """AI가 놓치거나 실패해도 항상 거친다."""
    return {"result": check_food(state["text"], state["context"], state["result"])}
