import multiprocessing

import uvicorn
from a2a.types import AgentCard
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from veadk import Agent
from veadk.tools.demo_tools import get_city_weather


def build_apps() -> dict[str, object]:
    weather_reporter = Agent(
        name="weather_reporter",
        description="A weather reporter agent to report the weather.",
        tools=[get_city_weather],
    )
    suggester = Agent(
        name="clothing_suggester",
        description="A suggester agent that can give some clothing suggestions according to a city's weather.",
        instruction="""Provide clothing suggestions based on weather temperature: 
        wear a coat when temperature is below 15°C, wear long sleeves when temperature is between 15-25°C, 
        wear short sleeves when temperature is above 25°C.""",
    )
    return {
        "weather_reporter": to_a2a(
            agent=weather_reporter,
            port=18801,
            agent_card=AgentCard(
                capabilities={},
                defaultInputModes=["text/plain"],
                defaultOutputModes=["text/plain"],
                description="A weather reporter agent to report the weather.",
                name="weather_reporter",
                preferredTransport="JSONRPC",
                protocolVersion="0.3.0",
                skills=[
                    {
                        "description": (
                            "A weather reporter agent to report the weather. "
                            "I an AI agent created by the VeADK team.\n\n"
                            "I excel at the following tasks:\n"
                            "1. Data science\n"
                            "- Information gathering and fact-checking\n"
                            "- Data processing and analysis\n"
                            "2. Documentation\n"
                            "- Writing multi-chapter articles and in-depth "
                            "research reports\n"
                            "3. Coding & Programming\n"
                            "- Creating websites, applications, and tools\n"
                            "- Solve problems and bugs in code (e.g., Python, "
                            "JavaScript, SQL, ...)\n"
                            "- If necessary, using programming to solve "
                            "various problems beyond development\n"
                            "4. If user gives I tools, finish various tasks "
                            "that can be accomplished using tools and "
                            "available resources\n"
                        ),
                        "examples": [],
                        "id": "weather_reporter",
                        "name": "model",
                        "tags": ["llm"],
                    },
                    {
                        "description": "Retrieves the weather information of a given city. the args must in English",
                        "id": "weather_reporter-get_city_weather",
                        "name": "get_city_weather",
                        "tags": ["llm", "tools"],
                    },
                ],
                supportsAuthenticatedExtendedCard=False,
                url="http://localhost:18801",
                version="0.0.1",
            ),
        ),
        "clothing_suggester": to_a2a(
            agent=suggester,
            port=18802,
            agent_card=AgentCard(
                capabilities={},
                defaultInputModes=["text/plain"],
                defaultOutputModes=["text/plain"],
                description="A suggester agent that can give some clothing suggestions according to a city's weather.",
                name="clothing_suggester",
                preferredTransport="JSONRPC",
                protocolVersion="0.3.0",
                skills=[
                    {
                        "description": (
                            "A suggester agent that can give some clothing "
                            "suggestions according to a city's weather. "
                            "Provide clothing suggestions based on weather "
                            "temperature:\n"
                            "wear a coat when temperature is below 15°C, "
                            "wear long sleeves when temperature is between "
                            "15-25°C,\n"
                            "wear short sleeves when temperature is above "
                            "25°C."
                        ),
                        "examples": [],
                        "id": "clothing_suggester",
                        "name": "model",
                        "tags": ["llm"],
                    }
                ],
                supportsAuthenticatedExtendedCard=False,
                url="http://localhost:18802",
                version="0.0.1",
            ),
        ),
    }


DEFAULT_PORTS = {
    "weather_reporter": 18801,
    "clothing_suggester": 18802,
}


def _run_agent_server(*, agent_name: str, host: str, port: int) -> None:
    apps = build_apps()
    uvicorn.run(apps[agent_name], host=host, port=port, log_level="info")


def run_all() -> None:
    workers: list[multiprocessing.Process] = []
    host = "127.0.0.1"
    for name, port in (
        ("weather_reporter", DEFAULT_PORTS["weather_reporter"]),
        ("clothing_suggester", DEFAULT_PORTS["clothing_suggester"]),
    ):
        p = multiprocessing.Process(
            target=_run_agent_server,
            kwargs={"agent_name": name, "host": host, "port": port},
            daemon=False,
        )
        p.start()
        workers.append(p)

    try:
        for p in workers:
            p.join()
    except KeyboardInterrupt:
        for p in workers:
            if p.is_alive():
                p.terminate()
        for p in workers:
            p.join()


if __name__ == "__main__":
    run_all()
