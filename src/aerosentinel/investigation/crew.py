import os

os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
os.environ["CREWAI_TRACING_ENABLED"] = "false"
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ.setdefault("DO_NOT_TRACK", "1")

from crewai import Agent, BaseLLM, Crew, Task  # noqa: E402
from crewai.flow.flow import Flow, listen, start  # noqa: E402
from pydantic import PrivateAttr  # noqa: E402

from aerosentinel.investigation.contracts import TOOL_RULES, Proposal  # noqa: E402
from aerosentinel.investigation.ollama import validate_proposal  # noqa: E402

ROLES = {
    "data": (
        "Data Reliability Engineer",
        "Review schema violations, missing values, invalid observations and feature drift.",
        {"get_data_quality_report", "get_drift_report"},
    ),
    "ml": (
        "ML Reliability Engineer",
        "Review model error, station metrics, feature contributions and training history.",
        {
            "get_prediction_metrics",
            "get_station_metrics",
            "get_training_history",
            "get_model_metadata",
            "get_feature_analysis",
            "get_drift_report",
        },
    ),
    "commander": (
        "Incident Commander",
        "Summarize the likely primary cause and recommend an advisory corrective action.",
        {
            "get_incident_evidence",
            "get_data_quality_report",
            "get_prediction_metrics",
            "get_station_metrics",
        },
    ),
}


class NativeAdapter(BaseLLM):
    _diagnose = PrivateAttr()

    def __init__(self, model, diagnose):
        super().__init__(model=model, temperature=0, max_tokens=256)
        self._diagnose = diagnose

    def supports_function_calling(self) -> bool:
        # Ollama tool calls are routed inside the bounded adapter.
        return False

    def call(self, messages, **kwargs) -> str:
        return "Final Answer: " + self._diagnose().model_dump_json()


class InvestigationFlow(Flow):
    def __init__(self, ollama, broker, strategy):
        super().__init__()
        self.ollama = ollama
        self.broker = broker
        self.strategy = strategy
        self.findings = []
        self.unsupported = 0

    def _stage(self, stage: str, *, anchor: bool):
        role, goal, tools = ROLES[stage]
        if self.strategy == "single":
            tools = set(TOOL_RULES)
        adapter = NativeAdapter(
            self.ollama.model,
            lambda: self.ollama.propose(
                goal,
                self.broker,
                tools,
                self.findings,
                anchor=anchor,
                explore=self.strategy == "single" or stage == "data",
                preload=(
                    "get_prediction_metrics",
                    "get_station_metrics",
                    "get_feature_analysis",
                    "get_model_metadata",
                    "get_training_history",
                )
                if stage == "ml"
                else (),
            ),
        )
        agent = Agent(
            role=role,
            goal=goal,
            backstory=goal,
            llm=adapter,
            max_iter=1,
            max_retry_limit=0,
            allow_delegation=False,
            allow_code_execution=False,
            verbose=False,
        )
        task = Task(
            description=goal,
            expected_output="A Pydantic investigation proposal.",
            agent=agent,
            output_pydantic=Proposal,
        )
        result = Crew(
            agents=[agent], tasks=[task], verbose=False, memory=False, tracing=False
        ).kickoff()
        proposal = result.pydantic or Proposal.model_validate_json(result.raw)
        if not validate_proposal(proposal, self.broker.facts, anchor=anchor):
            self.unsupported += 1
            return None
        return proposal

    @start()
    def data_reliability(self):
        if self.strategy == "multi":
            result = self._stage("data", anchor=False)
            if result:
                self.findings.append(result.model_dump(mode="json"))

    @listen(data_reliability)
    def ml_reliability(self):
        if self.strategy == "multi":
            result = self._stage("ml", anchor=False)
            if result:
                self.findings.append(result.model_dump(mode="json"))

    @listen(ml_reliability)
    def commander(self):
        return self._stage("commander", anchor=True)
