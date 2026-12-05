"""Expose subscription account bindings in AstrBot's model editor."""

from __future__ import annotations

from copy import deepcopy
from functools import wraps
from inspect import iscoroutinefunction, signature

FIELD = "qoder_oauth_account_id"
_STORED_FIELD = "oauth_account_id"
_HOOKS = "_qoder_subscribe_hooks"


def hook_original(current):
    """Unwrap our own dispatcher, not its marker copied by another plugin."""
    if getattr(current, "_qoder_hook_owner", None) is current:
        return current.__wrapped__
    return current


def install_hook(service_class, name, callback, openai_marker):
    """Keep one live Qoder callback when OpenAI wraps or reloads the same hook."""
    hooks = getattr(service_class, _HOOKS, None)
    if hooks is None:
        hooks = {}
        setattr(service_class, _HOOKS, hooks)
    slot = hooks.get(name)
    if slot is None:
        slot = {"callback": callback, "wrappers": []}
        hooks[name] = slot

        def dispatch(original):
            if iscoroutinefunction(original):

                @wraps(original, updated=())
                async def wrapper(*args, **kwargs):
                    active = slot["callback"]
                    if active is None:
                        return await original(*args, **kwargs)
                    return await active(original, *args, **kwargs)

            else:

                @wraps(original, updated=())
                def wrapper(*args, **kwargs):
                    active = slot["callback"]
                    if active is None:
                        return original(*args, **kwargs)
                    return active(original, *args, **kwargs)

            wrapper._qoder_hook_owner = wrapper
            slot["wrappers"].append(wrapper)
            return wrapper

        original = getattr(service_class, name)
        wrapper = dispatch(original)
        # OpenAI's unchanged reload removes its own old hook via this marker.
        # Give it a Qoder bridge around that original, not the bare host method.
        openai_original = getattr(original, openai_marker, None)
        if openai_original is not None:
            setattr(wrapper, openai_marker, dispatch(openai_original))
        setattr(service_class, name, wrapper)
    else:
        slot["callback"] = callback

    def remove():
        if slot["callback"] is not callback:
            return
        slot["callback"] = None
        current = getattr(service_class, name)
        if current in slot["wrappers"]:
            setattr(service_class, name, current.__wrapped__)
            hooks.pop(name)

    return remove


def install(coordinator):
    from astrbot.dashboard.services.config_service import ProviderConfigService

    removers = []

    def owned(model):
        return model.get("provider_source_id") == coordinator.default_source_id

    def decorate(model):
        if owned(model):
            model[FIELD] = coordinator.providers.model_binding(model["id"]) or ""

    def schema(original, service):
        result = original(service)
        if service.config is not coordinator.config():
            return result
        result = deepcopy(result)
        accounts = coordinator.providers.owned()
        result["config_schema"]["provider"]["items"][FIELD] = {
            "type": "string",
            "description": "绑定账号 / Account",
            "hint": "留空使用默认账号 / Leave blank to use the default account.",
            "options": [""] + [a["id"] for a in accounts],
            "labels": ["默认账号 / Default account"]
            + [a.get("name") or a["id"] for a in accounts],
            "invisible": len(accounts) < 2,
            "condition": {"provider_source_id": coordinator.default_source_id},
        }
        for model in result["providers"]:
            decorate(model)
        return result

    removers.append(
        install_hook(
            ProviderConfigService,
            "get_provider_schema",
            schema,
            "_openai_subscribe_model_original",
        )
    )

    async def save(original, service, *args, **kwargs):
        if service.config is not coordinator.config():
            return await original(service, *args, **kwargs)
        bound = signature(original).bind(service, *args, **kwargs)
        config = bound.arguments["config"]
        source_id = bound.arguments.get("source_id")
        current = next(
            (
                m
                for m in coordinator.config().get("provider", [])
                if m.get("id") == bound.arguments.get("provider_id")
            ),
            {},
        )
        if not (
            owned(config)
            or owned(current)
            or source_id == coordinator.default_source_id
        ):
            return await original(service, *args, **kwargs)
        config = deepcopy(config)
        if FIELD in config:
            config[_STORED_FIELD] = config.pop(FIELD)
        bound.arguments["config"] = config
        async with coordinator.providers.lock:
            if coordinator.check_write is not None:
                coordinator.check_write()
            account = config.get(_STORED_FIELD)
            if account is not None and not isinstance(account, str):
                raise ValueError("Invalid subscription account ID.")
            if account:
                coordinator.source(account)
            return await original(*bound.args, **bound.kwargs)

    for name in ("create_provider", "update_provider"):
        removers.append(
            install_hook(
                ProviderConfigService,
                name,
                save,
                "_openai_subscribe_model_original",
            )
        )

    def remove():
        for remove_hook in removers:
            remove_hook()

    return remove
