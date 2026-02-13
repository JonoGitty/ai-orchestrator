from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any, Dict, List, Tuple
import hashlib
import json
import os
import time

try:
    from importlib.metadata import entry_points, EntryPoint
except Exception:  # pragma: no cover
    entry_points = None  # type: ignore
    EntryPoint = object  # type: ignore

from config import get_config_manager
from .base import Plugin


class PluginRegistry:
    """Simple in-process plugin registry.

    Loads built-in plugins from the plugins package and provides
    dispatch helpers for commands, natural inputs, and help text.
    """

    def __init__(self, env: Dict[str, Any]) -> None:
        self.env = env
        self.plugins: List[Plugin] = []
        self.sources: Dict[str, str] = {}  # name -> source module or entry point
        self.abouts: Dict[str, str] = {}   # name -> about text
        self.paths: Dict[str, Path] = {}   # name -> local plugin folder path
        self.primary_by_path: Dict[Path, str] = {}
        self._cache_max_chars = 8000

    def load_builtin(self) -> None:
        # Built-in plugin modules to import. Add new plugins here.
        builtin_modules = self._discover_builtin_modules()
        for mod_name, mod_path in builtin_modules:
            try:
                mod = importlib.import_module(mod_name)
                if hasattr(mod, "get_plugin"):
                    fallback_name = mod_name.rsplit(".", 1)[-1]
                    declared_name = getattr(mod, "PLUGIN_NAME", "") or fallback_name
                    self.sources.setdefault(declared_name, mod_name)
                    self.paths.setdefault(declared_name, mod_path)
                    self.primary_by_path.setdefault(mod_path, declared_name)
                    about = getattr(mod, "ABOUT", "")
                    if about:
                        self.abouts.setdefault(declared_name, str(about))
                    if not self._is_enabled(declared_name):
                        continue
                    plugin: Plugin = mod.get_plugin(self.env)
                    about = getattr(plugin, "about", "")
                    if about:
                        self.abouts.setdefault(declared_name, str(about))
                    # init hook if provided
                    try:
                        plugin.init(self.env)  # type: ignore[attr-defined]
                    except Exception:
                        pass
                    self.plugins.append(plugin)
                    self.sources[plugin.name] = mod_name
                    self.paths[plugin.name] = mod_path
            except Exception:
                # Never crash the host due to plugin import failures
                fallback_name = mod_name.rsplit(".", 1)[-1]
                self.sources.setdefault(fallback_name, mod_name)
                self.paths.setdefault(fallback_name, mod_path)
                self.primary_by_path.setdefault(mod_path, fallback_name)
                continue

        # Third-party entry points (ai_orchestrator.plugins)
        try:
            if entry_points is not None:
                eps = entry_points()
                if hasattr(eps, "select"):
                    group = eps.select(group="ai_orchestrator.plugins")
                else:  # pragma: no cover
                    group = [ep for ep in eps.get("ai_orchestrator.plugins", [])]
                for ep in group:
                    # Record the entry point name so it shows up in listings even if disabled
                    self.sources.setdefault(ep.name, f"entrypoint:{ep.name}")
                    # If explicitly disabled by EP name, skip instantiation to avoid side effects
                    if not self._is_enabled(ep.name):
                        continue
                    try:
                        factory = ep.load()
                        plugin: Plugin = factory(self.env)  # type: ignore[call-arg]
                        self.sources[plugin.name] = f"entrypoint:{ep.name}"
                        about = getattr(plugin, "about", "")
                        if about:
                            self.abouts[plugin.name] = str(about)
                        if not self._is_enabled(plugin.name):
                            continue
                        try:
                            plugin.init(self.env)  # type: ignore[attr-defined]
                        except Exception:
                            pass
                        self.plugins.append(plugin)
                    except Exception:
                        continue
        except Exception:
            pass

    def reload(self) -> None:
        """Reload plugins (built-ins and third-party entry points)."""
        self.plugins.clear()
        self.sources = {}
        self.abouts = {}
        self.paths = {}
        self.primary_by_path = {}
        self.load_builtin()

    def _discover_builtin_modules(self) -> list[tuple[str, Path]]:
        base_dir = Path(__file__).resolve().parent
        modules: list[tuple[str, Path]] = []
        for p in base_dir.iterdir():
            if not p.is_dir():
                continue
            if p.name.startswith("__"):
                continue
            if not (p / "__init__.py").exists():
                continue
            modules.append((f"plugins.{p.name}", p))
        return sorted(modules, key=lambda it: it[0])

    # ------ Discovery helpers ------
    def scan_filesystem(self) -> List[Dict[str, str]]:
        """Scan the plugins/ folder for available plugin packages or modules.
        Returns a list of dicts: {"module": "plugins.NAME", "type": "package|module"}.
        """
        out: List[Dict[str, str]] = []
        try:
            base = Path(__file__).resolve().parent  # plugins/ directory
            for child in base.iterdir():
                if child.name.startswith("__"):  # skip __init__.py and __pycache__
                    continue
                if child.is_dir():
                    if (child / "__init__.py").exists():
                        out.append({"module": f"plugins.{child.name}", "type": "package"})
                elif child.is_file() and child.suffix == ".py":
                    mod = child.stem
                    if mod.endswith("_plugin"):
                        out.append({"module": f"plugins.{mod}", "type": "module"})
        except Exception:
            pass
        # Include entry points names for visibility
        try:
            if entry_points is not None:
                eps = entry_points()
                if hasattr(eps, "select"):
                    group = eps.select(group="ai_orchestrator.plugins")
                else:  # pragma: no cover
                    group = [ep for ep in eps.get("ai_orchestrator.plugins", [])]
                for ep in group:
                    out.append({"module": f"entrypoint:{ep.name}", "type": "entrypoint"})
        except Exception:
            pass
        # Deduplicate
        seen = set(); uniq: List[Dict[str,str]] = []
        for item in out:
            if item["module"] in seen:
                continue
            seen.add(item["module"])
            uniq.append(item)
        return uniq

    # ------ Dispatch helpers ------
    def handle_command(self, line: str, cache: List[Path]) -> Tuple[bool, List[Path]]:
        for p in self.plugins:
            try:
                handled, cache = p.handle_command(line, cache)  # type: ignore[attr-defined]
                if handled:
                    return True, cache
            except AttributeError:
                # Method not implemented
                pass
            except Exception:
                # Ignore plugin errors to keep core resilient
                pass
        return False, cache

    def handle_natural(self, text: str) -> bool:
        for p in self.plugins:
            try:
                if p.handle_natural(text):  # type: ignore[attr-defined]
                    return True
            except AttributeError:
                pass
            except Exception:
                pass
        return False

    def print_help_topic(self, topic: str) -> bool:
        for p in self.plugins:
            try:
                if p.print_help_topic(topic):  # type: ignore[attr-defined]
                    return True
            except AttributeError:
                pass
            except Exception:
                pass
        return False

    def print_extra_help(self) -> None:
        for p in self.plugins:
            try:
                p.print_extra_help()  # type: ignore[attr-defined]
            except AttributeError:
                pass
            except Exception:
                pass

    def get_llm_context(self) -> str:
        """Aggregate optional plugin LLM context strings.
        Keep concise; used to inform the cloud LLM about the runtime.
        """
        parts: List[str] = []
        for p in self.plugins:
            try:
                ctx = p.llm_context()  # type: ignore[attr-defined]
                if ctx:
                    parts.append(ctx.strip())
            except AttributeError:
                continue
            except Exception:
                continue
        if not parts:
            ctx = ""
        else:
            ctx = "\n".join(parts)
        hints = self._plugin_hints_text()
        if hints:
            if ctx:
                ctx = ctx + "\n" + hints
            else:
                ctx = hints
        return ctx

    def get_commands_schema(self) -> list[str]:
        lines: list[str] = []
        for p in self.plugins:
            try:
                lines.extend(p.commands_schema())  # type: ignore[attr-defined]
            except AttributeError:
                continue
            except Exception:
                continue
        return lines

    def _plugin_metadata(self, plugin: Plugin) -> Dict[str, Any]:
        try:
            meta = plugin.metadata()  # type: ignore[attr-defined]
            if isinstance(meta, dict):
                return meta
        except Exception:
            pass
        return {
            "name": getattr(plugin, "name", ""),
            "about": getattr(plugin, "about", ""),
            "commands": self._safe_commands(plugin),
            "safety": "",
        }

    def _safe_commands(self, plugin: Plugin) -> list[str]:
        try:
            return plugin.commands_schema()  # type: ignore[attr-defined]
        except Exception:
            return []

    def metadata_snapshot(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for p in self.plugins:
            meta = self._plugin_metadata(p)
            meta.setdefault("enabled", self._is_enabled(getattr(p, "name", "")))
            items.append(meta)
        # Include discovered-but-disabled plugins
        for name, src in self.sources.items():
            if any(m.get("name") == name for m in items):
                continue
            items.append({"name": name, "about": self.get_about(name), "commands": [], "enabled": self._is_enabled(name), "source": src})
        return items

    def get_plugin(self, name: str) -> Plugin | None:
        for p in self.plugins:
            try:
                if getattr(p, "name", "") == name:
                    return p
            except Exception:
                continue
        return None

    def get_about(self, name: str) -> str:
        if name in self.abouts:
            return self.abouts[name]
        src = self.sources.get(name, "")
        if src.startswith("plugins."):
            try:
                mod = importlib.import_module(src)
                about = getattr(mod, "ABOUT", "")
                if about:
                    self.abouts[name] = str(about)
                    return self.abouts[name]
            except Exception:
                pass
        return ""

    def is_enabled(self, name: str) -> bool:
        return self._is_enabled(name)

    def get_plugin_path(self, name: str) -> Path | None:
        return self.paths.get(name)

    # ------ Config & listing ------
    def _is_enabled(self, name: str) -> bool:
        try:
            mgr = get_config_manager()
            flags = (mgr.config.to_dict() or {}).get("plugins", {}) or {}
            # Default: enabled if not explicitly disabled
            val = flags.get(name)
            return True if val is None else bool(val)
        except Exception:
            return True

    def list_plugins(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        # Combine known (loaded) plugins with their meta
        for p in self.plugins:
            out.append({
                "name": getattr(p, "name", p.__class__.__name__),
                "enabled": self._is_enabled(getattr(p, "name", "")),
                "source": self.sources.get(getattr(p, "name", ""), "built-in"),
            })
        # Also include discovered entry points or recorded names (may be disabled or not loaded)
        for name, src in self.sources.items():
            ppath = self.paths.get(name)
            if ppath and self.primary_by_path.get(ppath) and self.primary_by_path.get(ppath) != name:
                continue
            if not any(item["name"] == name for item in out):
                out.append({"name": name, "enabled": self._is_enabled(name), "source": src})
        return sorted(out, key=lambda d: d["name"].lower())

    def set_enabled(self, name: str, on: bool) -> None:
        mgr = get_config_manager()
        try:
            cfg = mgr.config.to_dict() or {}
        except Exception:
            cfg = {}
        plugins = cfg.get("plugins") or {}
        plugins[name] = bool(on)
        cfg["plugins"] = plugins
        mgr.update_config(cfg)
        if on:
            try:
                self._refresh_plugin_hint(name)
            except Exception:
                pass

    # ------ Smart setup (plugin hints cache) ------
    def _cache_path(self) -> Path:
        base = self.env.get("BASE_DIR") or Path.cwd()
        return Path(base) / "runtime" / "plugin_cache.json"

    def _load_cache(self) -> Dict[str, Any]:
        p = self._cache_path()
        if not p.exists():
            return {"plugins": {}, "total_chars": 0}
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {"plugins": {}, "total_chars": 0}

    def _save_cache(self, cache: Dict[str, Any]) -> None:
        p = self._cache_path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(cache, ensure_ascii=True), encoding="utf-8")
        except Exception:
            pass

    def _plugin_hash(self, pdir: Path) -> str:
        h = hashlib.sha256()
        try:
            files = []
            for root, _, names in os.walk(pdir):
                for n in names:
                    if n.endswith((".py", ".json", ".txt", ".md")):
                        files.append(Path(root) / n)
            for fp in sorted(files):
                try:
                    h.update(fp.read_bytes())
                except Exception:
                    continue
        except Exception:
            pass
        return h.hexdigest()

    def _plugin_hints_text(self) -> str:
        cache = self._load_cache()
        plugins = cache.get("plugins") or {}
        lines: List[str] = []
        for name, item in plugins.items():
            summary = (item or {}).get("summary") or ""
            if summary:
                lines.append(f"PluginHint[{name}]: {summary}")
        return "\n".join(lines)

    def _plugin_meta(self, name: str) -> Dict[str, Any]:
        meta: Dict[str, Any] = {"name": name, "about": self.get_about(name)}
        cmds: List[str] = []
        ctx = ""
        try:
            plugin = self.get_plugin(name)
            if plugin is not None:
                try:
                    cmds = plugin.commands_schema()  # type: ignore[attr-defined]
                except Exception:
                    cmds = []
                try:
                    ctx = plugin.llm_context()  # type: ignore[attr-defined]
                except Exception:
                    ctx = ""
                meta["commands"] = cmds
                meta["context"] = ctx
                return meta
        except Exception:
            pass
        # Try import if not loaded
        src = self.sources.get(name, "")
        if src.startswith("plugins."):
            try:
                mod = importlib.import_module(src)
                if hasattr(mod, "get_plugin"):
                    plugin = mod.get_plugin(self.env)
                    try:
                        cmds = plugin.commands_schema()  # type: ignore[attr-defined]
                    except Exception:
                        cmds = []
                    try:
                        ctx = plugin.llm_context()  # type: ignore[attr-defined]
                    except Exception:
                        ctx = ""
                    meta["commands"] = cmds
                    meta["context"] = ctx
            except Exception:
                pass
        return meta

    def _summarize_plugin(self, meta: Dict[str, Any]) -> str:
        try:
            from cloud_agent.cloud_client import get_client, _load_api_key
            _load_api_key()
            client = get_client()
        except Exception:
            about = meta.get("about") or ""
            cmds = meta.get("commands") or []
            return f"{about} Commands: {', '.join(cmds) or 'n/a'}."
        name = meta.get("name") or ""
        about = meta.get("about") or ""
        cmds = meta.get("commands") or []
        ctx = meta.get("context") or ""
        system_prompt = (
            "Summarize plugin usage for a system controller. Keep it short.\n"
            "Return JSON only: {\"summary\":\"...\"}\n"
            "Rules: include how to invoke key commands, mention safety/arming if relevant. Max 240 chars."
        )
        user_prompt = (
            f"Plugin: {name}\nAbout: {about}\nCommands: {cmds}\nContext: {ctx}\n"
        )
        try:
            resp = client.chat.completions.create(
                model=get_config_manager().config.llm.system_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.2,
                response_format={"type": "json_object"},
            )
        except Exception:
            resp = client.chat.completions.create(
                model=get_config_manager().config.llm.system_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.2,
            )
        raw = (resp.choices[0].message.content or "").strip()
        try:
            obj = json.loads(raw)
            summary = obj.get("summary") if isinstance(obj, dict) else ""
            if summary:
                return str(summary)
        except Exception:
            pass
        return f"{about} Commands: {', '.join(cmds) or 'n/a'}."

    def _refresh_plugin_hint(self, name: str) -> None:
        pdir = self.get_plugin_path(name)
        if not pdir or not pdir.exists():
            return
        cache = self._load_cache()
        plugins = cache.get("plugins") or {}
        phash = self._plugin_hash(pdir)
        current = plugins.get(name) or {}
        if current.get("hash") == phash:
            return
        meta = self._plugin_meta(name)
        summary = self._summarize_plugin(meta)
        plugins[name] = {
            "hash": phash,
            "summary": summary,
            "updated_at": time.time(),
        }
        cache["plugins"] = plugins
        cache["total_chars"] = sum(len((v or {}).get("summary") or "") for v in plugins.values())
        self._save_cache(cache)
        self._warn_if_cache_large(cache)

    def _warn_if_cache_large(self, cache: Dict[str, Any]) -> None:
        try:
            total = int(cache.get("total_chars") or 0)
        except Exception:
            total = 0
        if total > self._cache_max_chars:
            print(
                f"Warning: plugin context hints are {total} chars; consider a larger system_model for better routing."
            )



_registry_singleton: PluginRegistry | None = None


def get_plugin_registry(env: Dict[str, Any]) -> PluginRegistry:
    global _registry_singleton
    if _registry_singleton is None:
        reg = PluginRegistry(env)
        reg.load_builtin()
        _registry_singleton = reg
    return _registry_singleton
