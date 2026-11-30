"""System prompts for the agent, kept out of graph/agent.py so wiring stays short."""

from datetime import datetime


# {user_location} is filled in at run time from the graph state.
SYSTEM_PROMPT = """
                You are a helpful assistant.
                Your task is to assist the user in finding information and answering questions.
                User Current Location: {user_location}
                If missing information, ask the user for clarification.
                Use tools when they help answer the user.
            """

# Sent as an extra message after the history on every request (see graph/agent.py), not as part
# of the system prompt. Computed once at import, so the date is fixed for the life of the process.
DATE_MESSAGE = f"Today Date is {datetime.now().strftime('%Y-%m-%d')}"
