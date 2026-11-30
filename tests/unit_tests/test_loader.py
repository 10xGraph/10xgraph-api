"""Unit tests for loader.py."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from injectq import InjectQ
from injectq.core.context import ContainerContext
from tenxgraph.core import CompiledGraph
from tenxgraph.core.graph import StateGraph
from tenxgraph.storage.checkpointer import BaseCheckpointer, InMemoryCheckpointer
from tenxgraph.storage.store import BaseStore

from tenxgraph_api import BaseAuth
from tenxgraph_api.src.app.core.auth.auth_config import AuthConfig
from tenxgraph_api.src.app.core.config.graph_config import GraphConfig, RemoteToolConfig
from tenxgraph_api.src.app.loader import (
    attach_all_modules,
    check_auth_at_boot,
    check_graph_container,
    load_and_bind_auth,
    load_auth,
    load_container,
    load_graph,
    load_store,
    load_thread_name_generator,
)
from tenxgraph_api.src.app.utils.thread_name_generator import ThreadNameGenerator


@pytest.mark.asyncio
async def test_load_graph_invalid_format():
    with pytest.raises(ValueError, match="Invalid graph path format"):
        await load_graph("invalid_path_no_colon")


@pytest.mark.asyncio
async def test_load_graph_success_callable():
    mock_graph = MagicMock(spec=CompiledGraph)
    mock_callable = MagicMock(return_value=mock_graph)

    mock_module = MagicMock()
    mock_module.my_graph = mock_callable

    with patch("importlib.import_module", return_value=mock_module) as mock_import:
        result = await load_graph("my_module:my_graph")
        assert result == mock_graph
        mock_import.assert_called_once_with("my_module")


@pytest.mark.asyncio
async def test_load_graph_success_async_callable():
    mock_graph = MagicMock(spec=CompiledGraph)
    mock_callable = AsyncMock(return_value=mock_graph)

    mock_module = MagicMock()
    mock_module.my_graph = mock_callable

    with patch("importlib.import_module", return_value=mock_module) as mock_import:
        result = await load_graph("my_module:my_graph")
        assert result == mock_graph


@pytest.mark.asyncio
async def test_load_graph_success_non_callable():
    class NonCallableGraph(CompiledGraph):
        def __init__(self):
            pass

    non_callable = NonCallableGraph()
    mock_module = MagicMock()
    mock_module.my_graph = non_callable

    with patch("importlib.import_module", return_value=mock_module):
        result = await load_graph("my_module:my_graph")
        assert result == non_callable


@pytest.mark.asyncio
async def test_load_graph_errors():
    # RuntimeError: app is None
    mock_module = MagicMock()
    mock_module.my_graph = None
    with patch("importlib.import_module", return_value=mock_module):
        with pytest.raises(Exception, match="Failed to obtain a runnable graph"):
            await load_graph("my_module:my_graph")

    # TypeError: Loaded object is not a CompiledGraph
    mock_module.my_graph = "not a graph"
    with patch("importlib.import_module", return_value=mock_module):
        with pytest.raises(Exception, match="Loaded object is not a CompiledGraph"):
            await load_graph("my_module:my_graph")

    # ModuleNotFoundError
    with patch("importlib.import_module", side_effect=ModuleNotFoundError("No module named foo")):
        with pytest.raises(ModuleNotFoundError):
            await load_graph("foo:bar")

    # AttributeError
    mock_module = MagicMock()
    del mock_module.bar
    with patch("importlib.import_module", return_value=mock_module):
        with pytest.raises(AttributeError):
            await load_graph("foo:bar")


def test_load_store():
    assert load_store(None) is None

    with pytest.raises(ValueError, match="Invalid store path format"):
        load_store("invalid")

    mock_store = MagicMock(spec=BaseStore)
    mock_module = MagicMock()
    mock_module.store = mock_store
    with patch("importlib.import_module", return_value=mock_module):
        assert load_store("mod:store") == mock_store

    # RuntimeError
    mock_module.store = None
    with patch("importlib.import_module", return_value=mock_module):
        with pytest.raises(Exception, match="Failed to obtain a BaseStore"):
            load_store("mod:store")

    # TypeError
    mock_module.store = "not store"
    with patch("importlib.import_module", return_value=mock_module):
        with pytest.raises(Exception, match="Loaded object is not a BaseStore"):
            load_store("mod:store")

    # ModuleNotFoundError
    with patch("importlib.import_module", side_effect=ModuleNotFoundError()):
        with pytest.raises(ModuleNotFoundError):
            load_store("mod:store")


def test_load_container():
    assert load_container(None) is None

    mock_container = MagicMock(spec=InjectQ)
    mock_module = MagicMock()
    mock_module.container = mock_container
    with patch("importlib.import_module", return_value=mock_module):
        assert load_container("mod:container") == mock_container
        mock_container.activate.assert_called_once()

    # Exception cases
    mock_module.container = "not container"
    with patch("importlib.import_module", return_value=mock_module):
        with pytest.raises(Exception, match="Failed to load InjectQ"):
            load_container("mod:container")


def test_load_auth():
    assert load_auth(None) is None

    with pytest.raises(ValueError, match="Invalid auth path format"):
        load_auth("invalid")

    class CustomAuth(BaseAuth):
        async def authenticate(self, *args, **kwargs):
            pass

    # Class subclass of BaseAuth
    mock_module = MagicMock()
    mock_module.auth = CustomAuth
    with patch("importlib.import_module", return_value=mock_module):
        result = load_auth("mod:auth")
        assert isinstance(result, CustomAuth)

    # Instance of BaseAuth
    auth_instance = CustomAuth()
    mock_module.auth = auth_instance
    with patch("importlib.import_module", return_value=mock_module):
        assert load_auth("mod:auth") == auth_instance

    # TypeError
    mock_module.auth = "not auth"
    with patch("importlib.import_module", return_value=mock_module):
        with pytest.raises(Exception, match=r"\[custom-class\].*not a BaseAuth subclass"):
            load_auth("mod:auth")

    # ModuleNotFoundError
    with patch("importlib.import_module", side_effect=ModuleNotFoundError()):
        with pytest.raises(ModuleNotFoundError):
            load_auth("mod:auth")


def test_load_thread_name_generator():
    assert load_thread_name_generator(None) is None

    class CustomGenerator(ThreadNameGenerator):
        async def generate_name(self, messages):
            return "name"

    # Class subclass
    mock_module = MagicMock()
    mock_module.generator = CustomGenerator
    with patch("importlib.import_module", return_value=mock_module):
        result = load_thread_name_generator("mod:generator")
        assert isinstance(result, CustomGenerator)

    # Instance
    gen_instance = CustomGenerator()
    mock_module.generator = gen_instance
    with patch("importlib.import_module", return_value=mock_module):
        assert load_thread_name_generator("mod:generator") == gen_instance

    # TypeError
    mock_module.generator = "not generator"
    with patch("importlib.import_module", return_value=mock_module):
        with pytest.raises(
            Exception, match="Loaded object is not a subclass or instance of ThreadNameGenerator"
        ):
            load_thread_name_generator("mod:generator")


def test_load_and_bind_auth():
    container = MagicMock(spec=InjectQ)

    # Path existence check failure
    with patch("pathlib.Path.exists", return_value=False):
        with pytest.raises(ValueError, match="Custom auth path does not exist"):
            load_and_bind_auth(container, AuthConfig(method="custom", path="custom_path.py:auth"))

    # Dotted path conversion to py file check; the RBAC part is set on the instance
    with patch("pathlib.Path.exists", return_value=True):
        with patch("tenxgraph_api.src.app.loader.load_auth") as mock_load_auth:
            mock_auth_instance = MagicMock(spec=BaseAuth)
            mock_load_auth.return_value = mock_auth_instance

            load_and_bind_auth(container, AuthConfig(method="custom", path="my.auth.path:auth"))
            container.bind_instance.assert_called_with(
                BaseAuth, mock_auth_instance, allow_none=True
            )
            assert mock_auth_instance.rbac is not None

    # auth off binds None
    load_and_bind_auth(container, None)
    container.bind_instance.assert_called_with(BaseAuth, None, allow_none=True)


def test_load_and_bind_auth_jwt_needs_no_path(monkeypatch, tmp_path):
    """The documented ``"auth": "jwt"`` config must boot (it has no path)."""
    from tenxgraph_api.src.app.core.auth.jwt_auth import JwtAuth
    from tenxgraph_api.src.app.core.config.graph_config import GraphConfig
    from tenxgraph_api.src.app.core.config.settings import get_settings

    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 32)
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    # Settings are cached; an earlier test may have cached them without a key.
    get_settings.cache_clear()
    try:
        config_file = tmp_path / "10xgraph.json"
        config_file.write_text('{"agent": "graph.react:app", "auth": "jwt"}')

        container = MagicMock(spec=InjectQ)
        load_and_bind_auth(container, GraphConfig(str(config_file)).auth_config())

        args, kwargs = container.bind_instance.call_args
        assert args[0] == BaseAuth
        assert isinstance(args[1], JwtAuth)
        assert args[1].rbac is not None
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_attach_all_modules():
    config = MagicMock(spec=GraphConfig)
    config.graph_path = "mod:graph"
    config.auth_config.return_value = None
    config.data = {}
    config.store_allow_tenant_mismatch = False
    config.thread_name_generator = "mod:generator"
    config.id_generator = None
    config.store_path = None
    config.cache_store = None
    config.remote_tools = [
        RemoteToolConfig(
            node="tools",
            name="read_clipboard",
            description="Read clipboard text.",
        )
    ]

    container = MagicMock(spec=InjectQ)

    mock_graph = MagicMock(spec=CompiledGraph)
    mock_graph._container = container
    mock_graph._checkpointer = None
    mock_generator = MagicMock(spec=ThreadNameGenerator)

    with (
        patch("tenxgraph_api.src.app.loader.load_graph", return_value=mock_graph),
        patch(
            "tenxgraph_api.src.app.loader.load_thread_name_generator", return_value=mock_generator
        ),
        patch("pathlib.Path.exists", return_value=True),
        patch(
            "tenxgraph_api.src.app.core.config.media_settings.get_media_settings"
        ) as mock_get_media_settings,
    ):
        mock_get_media_settings.return_value = MagicMock()

        result = await attach_all_modules(config, container)

        assert result == mock_graph
        mock_graph.attach_remote_tools.assert_called_once_with(
            [config.remote_tools[0].to_tool_schema()], "tools"
        )
        # verify bindings
        container.bind_instance.assert_any_call(BaseAuth, None, allow_none=True)
        container.bind_instance.assert_any_call(
            ThreadNameGenerator, mock_generator, allow_none=True
        )

        # Test branch where config has no thread name generator and no auth config
        config.thread_name_generator = "none"
        config.auth_config.return_value = None
        config.remote_tools = []

        container.reset_mock()
        await attach_all_modules(config, container)
        container.bind_instance.assert_any_call(ThreadNameGenerator, None, allow_none=True)
        container.bind_instance.assert_any_call(BaseAuth, None, allow_none=True)


# ---------------------------------------------------------------------------
# Boot check: the graph's container is the server's
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _keep_current_container():
    """StateGraph(container=...) activates its container; restore the current one after."""
    token = ContainerContext.set_current(ContainerContext.get_current())
    yield
    ContainerContext.reset_current(token)


def _graph_in(container: InjectQ | None) -> CompiledGraph:
    graph = StateGraph(container=container)
    graph.add_node("a", lambda state, config: state)
    graph.set_entry_point("a")
    return graph.compile(checkpointer=InMemoryCheckpointer())


def test_no_container_anywhere_boots():
    """Neither StateGraph(container=...) nor `injectq`: both use the global container."""
    server = InjectQ.get_instance()  # build_container's pick with `injectq` unset
    check_graph_container(_graph_in(None), server)


def test_the_same_container_in_both_places_boots():
    container = InjectQ()  # the one `injectq` names
    check_graph_container(_graph_in(container), container)


def test_a_different_container_refuses_boot():
    server, own = InjectQ(), InjectQ()
    graph = _graph_in(own)
    assert BaseCheckpointer not in server  # the lookups a request makes would miss
    with pytest.raises(ValueError, match="different InjectQ container than the one named by"):
        check_graph_container(graph, server)


def test_a_graph_container_without_injectq_refuses_boot():
    server = InjectQ.get_instance()  # build_container's pick with `injectq` unset
    graph = _graph_in(InjectQ())
    with pytest.raises(ValueError, match="or set neither"):
        check_graph_container(graph, server)


# ---------------------------------------------------------------------------
# Boot check: the shared auth rules
# ---------------------------------------------------------------------------


def _config(data: dict) -> GraphConfig:
    config = object.__new__(GraphConfig)  # skip reading a file
    config.data = data
    return config


@pytest.mark.parametrize(
    ("data", "rule"),
    [
        ({"authorization": "ownership"}, "authorization-removed"),
        ({"auth": {"roles_claim": "roles"}}, "rbac-without-auth"),
        ({"auth": {"method": "custom"}}, "custom-path"),
    ],
)
def test_boot_refuses_naming_the_rule(data, rule):
    with pytest.raises(ValueError, match=rule):
        check_auth_at_boot(_config(data), None, None)


def test_boot_passes_with_auth_off():
    check_auth_at_boot(_config({}), None, None)


def test_boot_refuses_tenant_claim_without_column_in_production(monkeypatch):
    from tenxgraph_api.src.app.core.config import settings as settings_module

    monkeypatch.setattr(settings_module, "get_settings", lambda: MagicMock(MODE="production"))
    data = {
        "auth": {
            "method": "jwt",
            "roles": {"member": {"permissions": ["graph:*"], "reach": "tenant"}},
            "tenant_claims": ["org_id"],
        }
    }
    with pytest.raises(ValueError, match="tenant-columns"):
        check_auth_at_boot(_config(data), MagicMock(tenant_column_names=()), None)


def test_boot_refuses_tenant_column_without_claim_in_production(monkeypatch):
    """Tenant columns on the checkpointer and auth on with no tenant_claims: every thread
    request would fail, so the boot refuses."""
    from tenxgraph_api.src.app.core.config import settings as settings_module

    monkeypatch.setattr(settings_module, "get_settings", lambda: MagicMock(MODE="production"))
    with pytest.raises(ValueError, match="not in auth.tenant_claims"):
        check_auth_at_boot(
            _config({"auth": "jwt"}), MagicMock(tenant_column_names=("org_id",)), None
        )


# ---------------------------------------------------------------------------
# G-28: per-process state warning
# ---------------------------------------------------------------------------


def _warn_container(checkpointer, cache_store=None):
    from unittest.mock import MagicMock

    from tenxgraph_api.src.app.core.cache_store import BaseCacheStore

    container = MagicMock()
    container.try_get.side_effect = lambda key: (
        cache_store if key is BaseCacheStore else checkpointer
    )
    return container


def test_warns_for_in_memory_checkpointer_and_missing_redis_in_production(monkeypatch, caplog):
    import logging

    from tenxgraph.storage.checkpointer import InMemoryCheckpointer

    from tenxgraph_api.src.app import loader

    monkeypatch.setattr(loader, "is_production", lambda: True)
    with caplog.at_level(logging.WARNING):
        loader.warn_per_process_state(_warn_container(InMemoryCheckpointer()))
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "InMemoryCheckpointer" in text
    assert "The cache store is in-memory" in text


def test_no_warning_in_single_process_development(monkeypatch, caplog):
    import logging

    from tenxgraph.storage.checkpointer import InMemoryCheckpointer

    from tenxgraph_api.src.app import loader

    monkeypatch.setattr(loader, "is_production", lambda: False)
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    with caplog.at_level(logging.WARNING):
        loader.warn_per_process_state(_warn_container(InMemoryCheckpointer()))
    assert not caplog.records


def test_web_concurrency_above_one_warns_even_in_development(monkeypatch, caplog):
    import logging
    from unittest.mock import MagicMock

    from tenxgraph_api.src.app import loader
    from tenxgraph_api.src.app.core.cache_store import InMemoryCacheStore, RedisCacheStore

    monkeypatch.setattr(loader, "is_production", lambda: False)
    monkeypatch.setenv("WEB_CONCURRENCY", "4")
    with caplog.at_level(logging.WARNING):
        shared = RedisCacheStore(client=MagicMock())
        loader.warn_per_process_state(_warn_container(None, shared))
        assert not caplog.records
        loader.warn_per_process_state(_warn_container(None, InMemoryCacheStore()))
    assert "The cache store is in-memory" in caplog.text


@pytest.mark.parametrize(
    ("setting", "cp_prefix", "warns"),
    [
        ("", "", False),  # no REDIS_KEY_PREFIX: nothing to compare
        ("prod", "prod:", False),
        ("prod", "prod", False),
        ("prod", "", True),
        ("prod", "other:", True),
    ],
)
def test_redis_key_prefix_warning(monkeypatch, caplog, setting, cp_prefix, warns):
    import logging
    from types import SimpleNamespace

    from tenxgraph_api.src.app import loader
    from tenxgraph_api.src.app.core.config import settings as settings_module

    monkeypatch.setattr(
        settings_module, "get_settings", lambda: MagicMock(REDIS_KEY_PREFIX=setting)
    )
    with caplog.at_level(logging.WARNING):
        loader.warn_redis_key_prefix(SimpleNamespace(redis_key_prefix=cp_prefix))
    assert ("redis_key_prefix='prod:'" in caplog.text) is warns


def test_redis_key_prefix_warning_skips_checkpointers_without_the_option(monkeypatch, caplog):
    import logging

    from tenxgraph_api.src.app import loader
    from tenxgraph_api.src.app.core.config import settings as settings_module

    monkeypatch.setattr(settings_module, "get_settings", lambda: MagicMock(REDIS_KEY_PREFIX="prod"))
    with caplog.at_level(logging.WARNING):
        loader.warn_redis_key_prefix(InMemoryCheckpointer())
        loader.warn_redis_key_prefix(None)
    assert not caplog.records


class TestCustomAuthPathForms:
    """``auth.path`` resolves like the other module:attr keys (project folder on sys.path)."""

    AUTH_SRC = (
        "from tenxgraph_api import BaseAuth\n"
        "class TokenAuth(BaseAuth):\n"
        "    async def authenticate(self, request, response, credential):\n"
        "        return {'user_id': 'u'}\n"
    )

    @pytest.fixture
    def project(self, tmp_path, monkeypatch):
        import sys

        (tmp_path / "auth_app.py").write_text(self.AUTH_SRC)
        pkg = tmp_path / "authpkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("")
        (pkg / "token_auth.py").write_text(self.AUTH_SRC)
        monkeypatch.chdir(tmp_path)
        monkeypatch.syspath_prepend(str(tmp_path))
        yield tmp_path
        for name in ("auth_app", "authpkg", "authpkg.token_auth"):
            sys.modules.pop(name, None)

    @pytest.mark.parametrize(
        "path",
        [
            "auth_app:TokenAuth",
            "auth_app.py:TokenAuth",
            "authpkg.token_auth:TokenAuth",
            "authpkg/token_auth.py:TokenAuth",
        ],
    )
    def test_path_forms_load(self, project, path):
        from tenxgraph_api.src.app.loader import _load_custom_auth

        assert _load_custom_auth(path).__class__.__name__ == "TokenAuth"

    @pytest.mark.parametrize("path", ["missing_mod:Cls", "pkg.missing:Cls", "nope/x.py:Cls"])
    def test_missing_module_names_path(self, project, path):
        from tenxgraph_api.src.app.loader import _load_custom_auth

        with pytest.raises(ValueError, match="Custom auth path does not exist"):
            _load_custom_auth(path)
