# ##[IF_POSTGRES]##
import os
# ##[/IF_POSTGRES]##

from tenxgraph.core.state import Message, MessageContextManager
from tenxgraph.prebuilt.agent import ReactAgent
# ##[IF_POSTGRES]##
from tenxgraph.storage.checkpointer import PgCheckpointer
# ##[/IF_POSTGRES]##
# ##[IF_SQLITE]##
from tenxgraph.storage.checkpointer import SqliteCheckpointer
# ##[/IF_SQLITE]##
# ##[IF_INMEM]##
from tenxgraph.storage.checkpointer import InMemoryCheckpointer
# ##[/IF_INMEM]##
# ##[IF_STORE]##
from tenxgraph.storage.store import PgVectorStore
# ##[/IF_STORE]##
# ##[IF_EMBED_GOOGLE]##
from tenxgraph.storage.store import GoogleEmbedding
# ##[/IF_EMBED_GOOGLE]##
# ##[IF_EMBED_OPENAI]##
from tenxgraph.storage.store import OpenAIEmbedding
# ##[/IF_EMBED_OPENAI]##
from dotenv import load_dotenv
from injectq import InjectQ

from graph.prompts import DATE_MESSAGE, SYSTEM_PROMPT
from graph.state import WeatherState
from graph.tools.weather_tool import get_weather
from graph.validators.manager import callback_manager


load_dotenv()

# Storage is chosen at init; run `10xgraph config` to review or change it.
# ##[IF_POSTGRES]##
# Durable thread state: Postgres keeps every thread, Redis caches the hot ones.
# Set DATABASE_URL and REDIS_URL in .env (see .env.example). The tables are created (or
# upgraded) when the server starts, so a fresh database needs no setup step.
#
# Postgres connections: every worker process opens its own pools, so
#   (checkpointer pool + store pool) x WEB_CONCURRENCY x replicas
# must stay under Postgres max_connections minus headroom (keep at least 15 free for admin,
# migrations and the worker). With the default max_connections of 100, WEB_CONCURRENCY=2 and
# 2 replicas: (10 + 5) x 2 x 2 = 60, which leaves 40 free (without the store: 10 x 2 x 2 = 40).
# asyncpg's own default is a fixed pool of 10 per process, which is why these are set
# explicitly. When you raise WEB_CONCURRENCY or replicas, lower max_size or raise
# max_connections (or put PgBouncer in front) so the product stays under the limit.
checkpointer = PgCheckpointer(
    postgres_dsn=os.getenv("DATABASE_URL"),
    pool_config={"min_size": 2, "max_size": 10},
    redis_url=os.getenv("REDIS_URL"),
)
# ##[/IF_POSTGRES]##
# ##[IF_SQLITE]##
# Durable thread state in a single local file. Fine for one process; use Postgres to run
# several workers.
checkpointer = SqliteCheckpointer(db_path="agent.db")
# ##[/IF_SQLITE]##
# ##[IF_INMEM]##
# Threads live only in this process: they are lost on restart and not shared between
# workers. Switch to a durable checkpointer before deploying.
checkpointer = InMemoryCheckpointer()
# ##[/IF_INMEM]##
# ##[IF_STORE]##

# Long-term memory in the same Postgres (pgvector).
store = PgVectorStore(
    # ##[IF_EMBED_GOOGLE]##
    embedding=GoogleEmbedding(),
    # ##[/IF_EMBED_GOOGLE]##
    # ##[IF_EMBED_OPENAI]##
    embedding=OpenAIEmbedding(),
    # ##[/IF_EMBED_OPENAI]##
    dsn=os.getenv("DATABASE_URL"),
    pool_config={"min_size": 1, "max_size": 5},  # see the connection math above
)
# ##[/IF_STORE]##

# Dependency injection container; 10xgraph.json points at it ("injectq": "graph.agent:container").
container = InjectQ.get_instance()

# Keep a context manager on every agent. Without one, every message of the thread is sent to
# the model on every turn, so latency and cost grow with the thread. Raise max_messages if the
# agent needs a longer memory; replace it with a summarizing manager for very long threads.
context_manager = MessageContextManager(
    max_messages=20,  # last 20 user messages will be kept in context
    remove_tool_msgs=True,
)

react_agent = ReactAgent(
    state=WeatherState(),
    model="$llm_model",
    provider="$llm_provider",
    system_prompt=[{"role": "system", "content": SYSTEM_PROMPT}],
    # Per-request context goes here, not in the system prompt, so the cached prefix stays stable.
    extra_messages=[Message.text_message(DATE_MESSAGE)],
    trim_context=True,
    tools=[get_weather],
    context_manager=context_manager,
    container=container,
)

app = react_agent.compile(
    checkpointer=checkpointer,
    # ##[IF_STORE]##
    store=store,
    # ##[/IF_STORE]##
    callback_manager=callback_manager,
)
