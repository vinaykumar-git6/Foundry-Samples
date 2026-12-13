"""Weather agent (Microsoft Agent Framework) hosted locally on http://localhost:8088 (Responses protocol)."""

import os

from agent_framework import Agent, tool
from agent_framework.foundry import FoundryChatClient
from agent_framework_foundry_hosting import ResponsesHostServer
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv
from pydantic import Field
from typing_extensions import Annotated

load_dotenv()

# Deterministic mock data so evaluation results are repeatable.
WEATHER = {
    "seattle": "rainy, 14°C, wind 12 km/h",
    "dubai": "sunny, 38°C, wind 8 km/h",
    "abu dhabi": "sunny, 37°C, humidity 55%",
    "london": "cloudy, 16°C, light drizzle",
    "new york": "partly cloudy, 22°C",
}


@tool(approval_mode="never_require")
def get_weather(location: Annotated[str, Field(description="City name, e.g. 'Dubai'.")]) -> str:
    """Get the current weather for a city."""
    return WEATHER.get(location.strip().lower(), f"No weather data available for {location}.")


def main() -> None:
    agent = Agent(
        client=FoundryChatClient(
            project_endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],
            model=os.environ["AZURE_AI_MODEL_DEPLOYMENT_NAME"],
            credential=DefaultAzureCredential(),
        ),
        name="weather-agent",
        instructions=(
            "You are a weather assistant. Always use the get_weather tool to answer weather questions. "
            "If the user asks something unrelated to weather, politely say you can only help with weather. "
            "Keep answers to one or two sentences."
        ),
        tools=[get_weather],
        default_options={"store": False},
    )
    ResponsesHostServer(agent).run()


if __name__ == "__main__":
    main()
