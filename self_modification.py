#!/usr/bin/env python3
"""Moteur d'auto-modification source de Sentinel.

Le moteur permet à Sentinel de proposer des versions candidates de modules
non structurels, de les tester et de ne promouvoir que celles qui apportent un
changement mesurable. En l'absence de fournisseur de génération configuré, il
produit un état explicite MODEL_UNAVAILABLE plutôt qu'une fausse mutation.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from artifact_paths import report_path
from notifier import SentinelNotifier
from proposal_manager import ProposalStore


@dataclass(frozen=True)
class PatchProposal:
    hypothesis: str
    files: dict[str, str]
    expected_gain: str


class SelfModificationEngine:
    """Génère, teste et applique des candidats de code dans un périmètre autorisé."""

    DEFAULT_ALLOWED_FILES = frozenset(
        {
            "learning_engine.py",
            "feedback_learning.py",
            "autonomy_kernel.py",
            "data_collector.py",
        }
    )

    def __init__(
        self,
        root: str | Path = ".",
        report_filename: str | Path | None = None,
        allowed_files: set[str] | frozenset[str] | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        default_report = (
            report_path("self_modification_report.json")
            if self.root == Path(".").resolve()
            else self.root / "self_modification_report.json"
        )
        self.report_filename = (
            default_report
            if report_filename is None
            else self.root / report_filename
        )
        self.allowed_files = frozenset(allowed_files or self.DEFAULT_ALLOWED_FILES)
        self.max_file_bytes = 120_000
        self.max_changed_files = 2
        self.max_prompt_chars = int(os.getenv("SELF_MODIFICATION_PROMPT_CHARS", "24000"))
        self.default_output_tokens = int(os.getenv("SELF_MODIFICATION_MAX_OUTPUT_TOKENS", "4096"))
        self.retry_output_tokens = (self.default_output_tokens, max(2048, self.default_output_tokens // 2), 1024)
        self.max_targets_per_cycle = max(1, int(os.getenv("SELF_MODIFICATION_MAX_TARGETS_PER_CYCLE", "1")))
        self.cooldown_filename = (
            report_path("self_modification_provider_cooldown.json")
            if self.root == Path(".").resolve()
            else self.root / "self_modification_provider_cooldown.json"
        )
        self.cooldown_seconds = max(60, int(os.getenv("SELF_MODIFICATION_COOLDOWN_SECONDS", "1800")))
        self._last_provider_diagnostic: dict[str, Any] = {}
        self.backlog_filename = (
            report_path("EVOLUTION_BACKLOG.json")
            if self.root == Path(".").resolve()
            else self.root / "EVOLUTION_BACKLOG.json"
        )
        self.proposal_store = ProposalStore(self.root)

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _read_sources(self) -> dict[str, str]:
        sources: dict[str, str] = {}
        for relative in sorted(self.allowed_files):
            path = self.root / relative
            if path.exists():
                sources[relative] = path.read_text(encoding="utf-8")
        return sources

    def _ordered_targets(self, sources: Mapping[str, str]) -> list[str]:
        """Privilégie les petits modules pour limiter une réponse JSON tronquée."""
        return sorted(sources, key=lambda path: (len(sources[path].encode("utf-8")), path))

    def _build_prompt(
        self,
        sources: Mapping[str, str],
        feedback: Mapping[str, Any],
        autonomy: Mapping[str, Any],
        *,
        target_file: str | None = None,
        compact: bool = False,
        backlog: Mapping[str, Any] | None = None,
    ) -> str:
        selected = {target_file: sources[target_file]} if target_file and target_file in sources else dict(sources)
        source_text = "\n\n".join(f"### FILE: {name}\n{content}" for name, content in selected.items())
        feedback_limit = 1800 if compact else 3500
        autonomy_limit = 1400 if compact else 2600
        source_limit = max(4000, self.max_prompt_chars - feedback_limit - autonomy_limit - 2600)
        source_text = source_text[:source_limit]
        truncation_note = "Le code affiché est complet." if len(source_text) < source_limit else "Le code est tronqué; retourne files=[] plutôt qu'un fichier incomplet."
        return f"""Tu es le générateur de candidats de Sentinel.

Objectif : proposer une seule amélioration atomique, ciblée et testable.
Modifie au maximum un fichier et un seul bloc/fonction, avec moins de 40 lignes
changées. Préserve tout le reste du fichier, évite les reformats et n'écris pas
un fichier entier lorsqu'une fonction utilitaire ou une règle de nettoyage suffit.
Ne modifie jamais les workflows, les secrets, les permissions, les commandes système,
les mécanismes de rollback, les tests de sécurité ou les règles d'intégrité.

Retourne uniquement un JSON valide, sans Markdown ni texte avant ou après, de la forme :
{{
  "hypothesis": "hypothèse falsifiable",
  "expected_gain": "métrique attendue et seuil",
  "files": [{{"path": "learning_engine.py", "content": "contenu Python complet"}}]
}}

Si aucune amélioration justifiée n'est possible, retourne files=[] et explique pourquoi.

Dernier feedback :
{json.dumps(dict(feedback), ensure_ascii=False, separators=(",", ":"))[:feedback_limit]}

État stratégique :
{json.dumps(dict(autonomy), ensure_ascii=False, separators=(",", ":"))[:autonomy_limit]}

Curiosité dirigée et erreurs à éviter :
{json.dumps(dict(backlog or {}), ensure_ascii=False, separators=(",", ":"))[:1400]}

Fichier cible : {target_file or 'sélectionner un fichier autorisé'}
Fichiers autorisés : {sorted(self.allowed_files)}

Code actuel :
{source_text}

{truncation_note}
"""

    @staticmethod
    def _build_json_repair_prompt(raw: str, error: str) -> str:
        """Demande une réémission structurée sans accepter ni exécuter la sortie invalide."""
        return f"""La réponse candidate suivante devait être un unique objet JSON pour Sentinel,
mais elle est invalide : {error}.

Retourne uniquement une version JSON corrigée de cette même réponse, sans Markdown ni explication.
Le champ `files` doit rester une liste d’objets {{"path": "fichier autorisé", "content": "texte Python complet"}}.
Chaque retour à la ligne et chaque guillemet dans `content` doit être échappé selon JSON.
N’ajoute aucun fichier, aucune commande, aucune URL, aucun secret ou changement de permission.

Réponse invalide à réparer :
{raw[:12000]}
"""

    def _load_cooldowns(self) -> dict[str, float]:
        try:
            payload = json.loads(self.cooldown_filename.read_text(encoding="utf-8"))
            return {str(key): float(value) for key, value in payload.items()}
        except (OSError, ValueError, TypeError):
            return {}

    def _load_backlog(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.backlog_filename.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _record_backlog(self, *, category: str, reason: str, evidence: Mapping[str, Any]) -> None:
        backlog = self._load_backlog()
        entries = backlog.get("entries", [])
        if not isinstance(entries, list):
            entries = []
        entries.append(
            {
                "created_at": self._now(),
                "category": category,
                "reason": str(reason)[:1000],
                "evidence": dict(evidence),
            }
        )
        backlog["entries"] = entries[-100:]
        self.backlog_filename.parent.mkdir(parents=True, exist_ok=True)
        self.backlog_filename.write_text(
            json.dumps(backlog, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _save_cooldowns(self, cooldowns: Mapping[str, float]) -> None:
        self.cooldown_filename.write_text(
            json.dumps(dict(cooldowns), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _provider_on_cooldown(self, provider: str) -> bool:
        return self._load_cooldowns().get(provider.lower(), 0.0) > datetime.now(timezone.utc).timestamp()

    def _set_provider_cooldown(self, provider: str, retry_after: int | None = None) -> None:
        seconds = max(60, min(3600, retry_after or self.cooldown_seconds))
        cooldowns = self._load_cooldowns()
        cooldowns[provider.lower()] = datetime.now(timezone.utc).timestamp() + seconds
        self._save_cooldowns(cooldowns)

    def _post_with_contract_fallback(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        *,
        timeout: int,
        provider: str,
    ) -> requests.Response:
        """Retry HTTP 400 once without provider-specific structured-output controls.

        JSON remains enforced by the prompt and by ``_parse_proposal``. The retry
        is limited to a contract mismatch and never retries arbitrary failures.
        """
        self._last_provider_diagnostic = {
            "provider": provider.upper(),
            "endpoint_host": url.split("/", 3)[2] if "://" in url else "configured",
            "contract_retry": False,
        }
        response = requests.post(url, headers=dict(headers), json=dict(payload), timeout=timeout)
        try:
            response.raise_for_status()
            return response
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status != 400:
                raise
            fallback_payload = json.loads(json.dumps(payload))
            changed = False
            if "response_format" in fallback_payload:
                fallback_payload.pop("response_format", None)
                changed = True
            generation_config = fallback_payload.get("generationConfig")
            if isinstance(generation_config, dict) and "responseMimeType" in generation_config:
                generation_config.pop("responseMimeType", None)
                changed = True
            if "nvext" in fallback_payload:
                fallback_payload.pop("nvext", None)
                changed = True
            if not changed:
                raise
            self._last_provider_diagnostic["contract_retry"] = True
            response = requests.post(url, headers=dict(headers), json=fallback_payload, timeout=timeout)
            response.raise_for_status()
            return response

    def _call_provider(
        self,
        prompt: str,
        *,
        output_tokens: int | None = None,
        excluded_providers: set[str] | frozenset[str] | None = None,
    ) -> tuple[str | None, str]:
        output_tokens = output_tokens or self.default_output_tokens
        self._last_provider_diagnostic = {}
        requested_provider = (os.getenv("SELF_MODIFICATION_PROVIDER") or "auto").lower()
        excluded = {str(item).lower() for item in (excluded_providers or set())}
        configured_url = os.getenv("SELF_MODIFICATION_MODEL_URL") or os.getenv("MODEL_API_URL") or os.getenv("OLLAMA_BASE_URL")
        github_token = os.getenv("GITHUB_TOKEN")
        openrouter_key = os.getenv("OPENROUTER_API_KEY")
        google_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_GEMINI_API_KEY")
        cloudflare_token = os.getenv("CLOUDFLARE_API_TOKEN") or os.getenv("CF_API_TOKEN")
        cloudflare_account = os.getenv("CLOUDFLARE_ACCOUNT_ID") or os.getenv("CF_ACCOUNT_ID")
        replicate_token = os.getenv("REPLICATE_API_TOKEN") or os.getenv("REPLICATE_API_KEY")
        provider = requested_provider
        if provider in excluded:
            provider = "auto"
        if provider == "auto":
            candidates: list[str] = []
            if github_token:
                candidates.append("github_models")
            if configured_url:
                candidates.append("ollama" if ("/api/generate" in configured_url or "11434" in configured_url or os.getenv("OLLAMA_BASE_URL")) else "generic")
            if cloudflare_token and cloudflare_account:
                candidates.append("cloudflare")
            if os.getenv("NVIDIA_API_KEY"):
                candidates.append("nvidia")
            if openrouter_key:
                candidates.append("openrouter")
            if google_key:
                candidates.append("google")
            if os.getenv("GROQ_API_KEY"):
                candidates.append("groq")
            if replicate_token and (os.getenv("REPLICATE_MODEL_VERSION") or os.getenv("REPLICATE_MODEL")):
                candidates.append("replicate")
            if os.getenv("SELF_MODIFICATION_API_KEY") or os.getenv("MODEL_API_KEY"):
                candidates.append("generic")
            if os.getenv("HF_API_KEY"):
                candidates.append("huggingface")
            provider = next(
                (
                    item
                    for item in dict.fromkeys(candidates)
                    if item not in excluded and not self._provider_on_cooldown(item)
                ),
                "",
            )
            if not provider:
                return None, "PROVIDER_COOLDOWN:all"
        elif self._provider_on_cooldown(provider):
            return None, f"PROVIDER_COOLDOWN:{provider.upper()}"

        model = os.getenv("SELF_MODIFICATION_MODEL") or "Qwen/Qwen2.5-Coder-7B-Instruct"
        token = (
            google_key if provider in {"google", "gemini"} else
            cloudflare_token if provider in {"cloudflare", "workers_ai"} else
            replicate_token if provider == "replicate" else
            github_token if provider == "github_models" else
            openrouter_key if provider == "openrouter" else
            os.getenv("SELF_MODIFICATION_API_KEY") or os.getenv("MODEL_API_KEY") or
            os.getenv("GROQ_API_KEY") or os.getenv("NVIDIA_API_KEY") or os.getenv("HF_API_KEY")
        )
        url = configured_url
        if provider in {"google", "gemini"}:
            model = os.getenv("GOOGLE_MODEL") or os.getenv("GEMINI_MODEL") or os.getenv("SELF_MODIFICATION_MODEL") or "gemini-3.5-flash"
            url = os.getenv("GOOGLE_API_URL") or f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        elif provider in {"cloudflare", "workers_ai"}:
            model = os.getenv("CLOUDFLARE_MODEL") or "@cf/meta/llama-3.1-8b-instruct-fast"
            url = os.getenv("CLOUDFLARE_API_URL") or (
                f"https://api.cloudflare.com/client/v4/accounts/{cloudflare_account}/ai/run/{model}"
                if cloudflare_account else ""
            )
        elif provider == "replicate":
            url = os.getenv("REPLICATE_API_URL") or "https://api.replicate.com/v1/predictions"
            model = os.getenv("REPLICATE_MODEL") or model
        elif provider == "github_models":
            url = os.getenv("GITHUB_MODELS_URL") or "https://models.github.ai/inference/chat/completions"
            model = os.getenv("GITHUB_MODELS_MODEL") or "openai/gpt-4o-mini"
        elif provider == "openrouter":
            url = os.getenv("OPENROUTER_URL") or "https://openrouter.ai/api/v1/chat/completions"
            model = os.getenv("OPENROUTER_MODEL") or "qwen/qwen2.5-coder-32b-instruct"
        elif provider == "ollama":
            url = configured_url or os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434/api/generate"
            model = os.getenv("OLLAMA_MODEL") or os.getenv("SELF_MODIFICATION_MODEL") or "qwen2.5-coder:7b"
        elif not url and provider == "groq" and token:
            url = "https://api.groq.com/openai/v1/chat/completions"
            model = os.getenv("SELF_MODIFICATION_MODEL") or "openai/gpt-oss-120b"
        elif not url and provider in {"nvidia", "nim"} and token:
            url = "https://integrate.api.nvidia.com/v1/chat/completions"
            model = os.getenv("SELF_MODIFICATION_MODEL") or "qwen/qwen3-coder-480b-a35b-instruct"
        elif not url and token:
            url = f"https://api-inference.huggingface.co/models/{model}"
        if not url or (
            provider in {"google", "gemini", "replicate", "github_models", "openrouter"}
            and not token
        ) or (provider in {"cloudflare", "workers_ai"} and not token):
            return None, "MODEL_UNAVAILABLE"

        headers = {"Content-Type": "application/json"}
        if token and provider not in {"google", "gemini"}:
            headers["Authorization"] = f"Bearer {token}"
        try:
            if provider in {"cloudflare", "workers_ai"} or "api.cloudflare.com/client/v4/accounts/" in url and "/ai/run/" in url:
                request_payload = {
                    "messages": [
                        {"role": "system", "content": "Return only one valid JSON object. Never use Markdown fences. Escape every newline and quote inside file content."},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.1,
                    "max_tokens": output_tokens,
                }
                if os.getenv("SELF_MODIFICATION_JSON_MODE", "true").lower() == "true":
                    request_payload["response_format"] = {"type": "json_object"}
                response = self._post_with_contract_fallback(
                    url, headers, request_payload, timeout=120, provider="cloudflare"
                )
                payload = response.json()
                result = payload.get("result", payload) if isinstance(payload, dict) else {}
                if isinstance(result, dict):
                    text = result.get("response") or result.get("text")
                    if isinstance(text, str):
                        return text, "CLOUDFLARE"
                    choices = result.get("choices", [])
                    if choices and isinstance(choices[0], dict):
                        message = choices[0].get("message", {})
                        if isinstance(message, dict) and isinstance(message.get("content"), str):
                            return message["content"], "CLOUDFLARE"
                return None, "EMPTY_CLOUDFLARE_RESPONSE"

            if provider in {"google", "gemini"} or "generativelanguage.googleapis.com" in url:
                headers["x-goog-api-key"] = token or ""
                google_payload = {
                    "system_instruction": {"parts": [{"text": "Return only one valid JSON object. Never use Markdown fences."}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.1,
                        "maxOutputTokens": output_tokens,
                        "responseMimeType": "application/json" if os.getenv("SELF_MODIFICATION_JSON_MODE", "true").lower() == "true" else "text/plain",
                    },
                }
                response = self._post_with_contract_fallback(
                    url, headers, google_payload, timeout=120, provider="google"
                )
                payload = response.json()
                candidates = payload.get("candidates", []) if isinstance(payload, dict) else []
                parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
                text = "".join(str(part.get("text", "")) for part in parts if isinstance(part, dict))
                return (text, "GOOGLE") if text.strip() else (None, "EMPTY_GOOGLE_RESPONSE")

            if provider == "replicate":
                version = os.getenv("REPLICATE_MODEL_VERSION")
                if not version:
                    return None, "MODEL_UNAVAILABLE"
                response = requests.post(
                    url,
                    headers={**headers, "Prefer": "wait=60"},
                    json={"version": version, "input": {"prompt": prompt, "max_new_tokens": output_tokens, "temperature": 0.1}},
                    timeout=120,
                )
                response.raise_for_status()
                payload = response.json()
                output = payload.get("output") if isinstance(payload, dict) else None
                if isinstance(output, list):
                    output = "".join(str(item) for item in output)
                if isinstance(output, str):
                    return output, "REPLICATE"
                return None, "PROVIDER_ERROR:REPLICATE_ASYNC"

            if "/api/generate" in url or "11434" in url:
                endpoint = url if "/api/generate" in url else f"{url.rstrip('/')}/api/generate"
                response = requests.post(endpoint, headers=headers, json={"model": model, "prompt": prompt, "stream": False}, timeout=90)
                response.raise_for_status()
                text = response.json().get("response")
                return (text, "OLLAMA") if isinstance(text, str) and text.strip() else (None, "EMPTY_OLLAMA_RESPONSE")

            if "/chat/completions" in url or "api.groq.com" in url or "integrate.api.nvidia.com" in url:
                request_payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "Return only one valid JSON object. Never use Markdown fences. Escape every newline and quote inside file content."},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.1,
                    "max_tokens": output_tokens,
                }
                if os.getenv("SELF_MODIFICATION_JSON_MODE", "true").lower() == "true":
                    if provider in {"nvidia", "nim"}:
                        request_payload["nvext"] = {
                            "guided_json": {
                                "type": "object",
                                "properties": {
                                    "hypothesis": {"type": "string"},
                                    "expected_gain": {"type": "string"},
                                    "files": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "properties": {
                                                "path": {"type": "string"},
                                                "content": {"type": "string"},
                                            },
                                            "required": ["path", "content"],
                                        },
                                    },
                                },
                                "required": ["hypothesis", "expected_gain", "files"],
                            }
                        }
                    else:
                        request_payload["response_format"] = {"type": "json_object"}
                response = self._post_with_contract_fallback(
                    url, headers, request_payload, timeout=120, provider=provider
                )
                payload = response.json()
                choices = payload.get("choices", []) if isinstance(payload, dict) else []
                if choices and isinstance(choices[0], dict):
                    message = choices[0].get("message", {})
                    if isinstance(message, dict):
                        text = message.get("content")
                        if isinstance(text, str) and text.strip():
                            return text, provider.upper() if provider != "auto" else "OPENAI_COMPATIBLE"
                        return None, f"EMPTY_{provider.upper()}_RESPONSE"
                return None, "EMPTY_OPENAI_COMPATIBLE_RESPONSE"

            if "api-inference.huggingface.co" in url:
                response = requests.post(url, headers=headers, json={"inputs": prompt, "parameters": {"max_new_tokens": output_tokens, "temperature": 0.1, "return_full_text": False}}, timeout=120)
                response.raise_for_status()
                payload = response.json()
                if isinstance(payload, list) and payload and isinstance(payload[0], dict):
                    text = payload[0].get("generated_text")
                    return (text, "HUGGINGFACE_INFERENCE") if isinstance(text, str) and text.strip() else (None, "EMPTY_HUGGINGFACE_RESPONSE")
                if isinstance(payload, dict):
                    text = payload.get("generated_text")
                    return (text, "HUGGINGFACE_INFERENCE") if isinstance(text, str) and text.strip() else (None, "EMPTY_HUGGINGFACE_RESPONSE")
                return None, "EMPTY_HUGGINGFACE_RESPONSE"

            response = requests.post(url, headers=headers, json={"model": model, "prompt": prompt, "temperature": 0.1}, timeout=90)
            response.raise_for_status()
            payload = response.json()
            if isinstance(payload, dict):
                text = payload.get("response") or payload.get("generated_text") or payload.get("text")
                return (text, "GENERIC_API") if isinstance(text, str) and text.strip() else (None, "EMPTY_GENERIC_API_RESPONSE")
            return None, "EMPTY_PROVIDER_RESPONSE"
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "unknown"
            if status == 429:
                retry_after = None
                if exc.response is not None:
                    try:
                        retry_after = int(exc.response.headers.get("retry-after", ""))
                    except (ValueError, TypeError):
                        retry_after = None
                self._set_provider_cooldown(provider, retry_after)
            return None, f"PROVIDER_ERROR:HTTP_{status}"
        except (requests.RequestException, ValueError, TypeError) as exc:
            return None, f"PROVIDER_ERROR:{type(exc).__name__}"

    @staticmethod
    def _extract_json(raw: str) -> dict[str, Any]:
        text = raw.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            text = "\n".join(lines[1:-1])
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("réponse sans objet JSON")
        candidate = text[start : end + 1]
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError as first_error:
            # Certains modèles renvoient le contenu Python avec des retours à la
            # ligne littéraux dans la chaîne `content`. On ne répare que cette
            # anomalie, en respectant les séquences d’échappement existantes.
            repaired: list[str] = []
            in_string = False
            escaped = False
            for char in candidate:
                if char == '"' and not escaped:
                    in_string = not in_string
                if char == "\n" and in_string:
                    repaired.append("\\n")
                elif char == "\r" and in_string:
                    repaired.append("\\r")
                elif char == "\t" and in_string:
                    repaired.append("\\t")
                else:
                    repaired.append(char)
                escaped = char == "\\" and not escaped
                if char != "\\":
                    escaped = False
            try:
                payload = json.loads("".join(repaired))
            except json.JSONDecodeError:
                raise first_error
        if not isinstance(payload, dict):
            raise TypeError("réponse JSON invalide")
        return payload

    def _parse_proposal(self, raw: str | None) -> PatchProposal:
        if not raw:
            raise ValueError("réponse vide")
        payload = self._extract_json(raw)
        entries = payload.get("files", [])
        if not isinstance(entries, list) or len(entries) > self.max_changed_files:
            raise ValueError("nombre de fichiers candidats non autorisé")
        files: dict[str, str] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                raise TypeError("entrée de fichier invalide")
            path = entry.get("path")
            content = entry.get("content")
            if not isinstance(path, str) or not isinstance(content, str):
                raise TypeError("path/content invalides")
            is_existing = path in self.allowed_files
            is_skill = (
                path.startswith("src/skills/")
                and path.endswith(".py")
                and not path.startswith("src/skills/../")
            )
            is_skill_test = (
                path.startswith("tests/skills/test_")
                and path.endswith(".py")
            )
            if (
                not (is_existing or is_skill or is_skill_test)
                or Path(path).is_absolute()
                or ".." in Path(path).parts
            ):
                raise ValueError(f"fichier non autorisé: {path}")
            if len(content.encode("utf-8")) > self.max_file_bytes:
                raise ValueError(f"fichier trop volumineux: {path}")
            files[path] = content
        skill_modules = {
            path
            for path in files
            if path.startswith("src/skills/") and path.endswith(".py")
        }
        skill_tests = {
            path
            for path in files
            if path.startswith("tests/skills/test_") and path.endswith(".py")
        }
        if skill_modules:
            expected_tests = {
                f"tests/skills/test_{Path(path).stem}.py"
                for path in skill_modules
            }
            if skill_tests != expected_tests:
                raise ValueError("nouveau skill exige son test correspondant")
        if skill_tests and not skill_modules:
            raise ValueError("test de skill sans module correspondant")
        hypothesis = str(payload.get("hypothesis", "hypothèse non fournie"))[:1000]
        expected_gain = str(payload.get("expected_gain", "gain non fourni"))[:1000]
        return PatchProposal(hypothesis=hypothesis, files=files, expected_gain=expected_gain)

    @staticmethod
    def _sanitize_candidate_content(content: str) -> str:
        """Nettoie les réponses sérialisées avant toute écriture dans le bac à sable."""
        text = content.strip()
        text = (
            text.replace("\\n", "\n")
            .replace("\\t", "\t")
            .replace('\\"', '"')
            .replace("\\\\", "\\")
        )
        lines = text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines)

    @staticmethod
    def _build_repair_prompt(
        proposal: PatchProposal,
        test_details: Mapping[str, Any],
        attempt: int,
    ) -> str:
        error_output = "\n".join(
            str(test_details.get(name, ""))
            for name in ("compile_output", "test_output", "benchmark_output")
            if test_details.get(name)
        )
        return f"""Tu es le modèle de réparation collaborative de Sentinel.

Tentative de réparation {attempt}/3.
Voici le code proposé et l'erreur exacte obtenue dans le bac à sable.
Explique la cause puis retourne uniquement un JSON valide avec la même forme
{{"hypothesis":"...", "expected_gain":"...", "files":[{{"path":"...", "content":"..."}}]}}.
Corrige uniquement les erreurs observées, sans modifier les workflows, secrets,
permissions, mécanismes de rollback ou commandes système dangereuses.

CODE PROPOSÉ:
{json.dumps(proposal.files, ensure_ascii=False)[:18000]}

ERREUR EXACTE:
{error_output[-12000:]}
"""

    def _repair_candidate(
        self,
        *,
        proposal: PatchProposal,
        candidate_root: Path,
        baseline_score: float,
        test_details: Mapping[str, Any],
        current_provider: str,
    ) -> tuple[PatchProposal, dict[str, Any], float, list[dict[str, Any]]]:
        """Tente jusqu'à trois corrections via des fournisseurs alternatifs."""
        repairs: list[dict[str, Any]] = []
        current = proposal
        details = dict(test_details)
        score = self._score(details, current)
        for attempt in range(1, 4):
            prompt = self._build_repair_prompt(current, details, attempt)
            raw, provider = self._call_provider(
                prompt,
                output_tokens=min(2048, self.default_output_tokens),
                excluded_providers={current_provider},
            )
            repair: dict[str, Any] = {
                "attempt": attempt,
                "provider": provider,
            }
            if raw is None:
                repair["error"] = provider
                repairs.append(repair)
                continue
            try:
                repaired = self._parse_proposal(raw)
                valid, reason = self._validate_structure(repaired)
                if not valid:
                    repair["error"] = reason
                    repairs.append(repair)
                    continue
                sanitized = {
                    path: self._sanitize_candidate_content(content)
                    for path, content in repaired.files.items()
                }
                current = PatchProposal(
                    hypothesis=repaired.hypothesis,
                    files=sanitized,
                    expected_gain=repaired.expected_gain,
                )
                for path, content in current.files.items():
                    destination = candidate_root / path
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_text(content, encoding="utf-8")
                passed, details = self._run_candidate_tests(candidate_root, current.files)
                score = self._score(details, current)
                details["baseline_benchmark_score"] = baseline_score
                details["measured_gain"] = round(score - baseline_score, 6)
                repair["passed"] = passed
                repair["candidate_score"] = score
                repairs.append(repair)
                if passed and score > baseline_score:
                    break
            except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
                repair["error"] = str(exc)[:1000]
                repairs.append(repair)
        return current, details, score, repairs

    def _validate_structure(self, proposal: PatchProposal) -> tuple[bool, str]:
        if not proposal.files:
            return False, "NO_CHANGE_PROPOSED"
        forbidden_process_markers = (
            "subprocess",
            "os.system(",
            "os.popen(",
            "eval(",
            "exec(",
            "git push --force",
            "SELF_MODIFICATION_MODEL_URL",
        )
        for content in proposal.files.values():
            if any(marker in content for marker in forbidden_process_markers):
                if "SELF_MODIFICATION_MODEL_URL" in content:
                    return False, "self_provider_mutation_forbidden"
                if "git push --force" in content or "os.system(" in content or "os.popen(" in content:
                    return False, "forbidden_unbounded_side_effect"
                return False, "forbidden_process_control"
        return True, "structure_valid"

    def _run_independent_benchmark(self, root: Path) -> dict[str, Any]:
        """Exécute le benchmark de transfert dans le dépôt indiqué.

        Le benchmark est lancé dans un sous-processus et son rapport est lu comme
        une preuve externe au générateur. Une erreur ou une sortie invalide ne
        peut jamais devenir un score implicite favorable.
        """
        try:
            result = subprocess.run(
                [sys.executable, "-m", "transfer_benchmark"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            raw = result.stdout.strip()
            payload = json.loads(raw) if raw else {}
            score = payload.get("score") if isinstance(payload, dict) else None
            return {
                "ok": result.returncode == 0 and isinstance(payload, dict) and isinstance(score, (int, float)),
                "returncode": result.returncode,
                "score": float(score) if isinstance(score, (int, float)) else None,
                "transfer_verified": bool(payload.get("transfer_verified")) if isinstance(payload, dict) else False,
                "report": payload if isinstance(payload, dict) else {},
                "output": (result.stdout + result.stderr)[-5000:],
            }
        except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
            return {"ok": False, "returncode": None, "score": None, "transfer_verified": False, "report": {}, "output": str(exc)}

    def _run_candidate_tests(self, candidate_root: Path, files: Mapping[str, str]) -> tuple[bool, dict[str, Any]]:
        compile_targets = [str(candidate_root / path) for path in files if path.endswith(".py")]
        compile_result = subprocess.run(
            [sys.executable, "-m", "py_compile", *compile_targets],
            cwd=candidate_root,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        test_targets = ["tests/test_feedback_learning.py", "tests/test_autonomy_kernel.py"]
        if (candidate_root / "tests" / "skills").is_dir():
            test_targets.append("tests/skills")
        test_result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *test_targets],
            cwd=candidate_root,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        benchmark = self._run_independent_benchmark(candidate_root)
        details = {
            "compile_returncode": compile_result.returncode,
            "compile_output": (compile_result.stdout + compile_result.stderr)[-4000:],
            "test_returncode": test_result.returncode,
            "test_output": (test_result.stdout + test_result.stderr)[-6000:],
            "benchmark_returncode": benchmark.get("returncode"),
            "benchmark_score": benchmark.get("score"),
            "benchmark_transfer_verified": benchmark.get("transfer_verified", False),
            "benchmark_report": benchmark.get("report", {}),
            "benchmark_output": benchmark.get("output", ""),
        }
        return compile_result.returncode == 0 and test_result.returncode == 0 and bool(benchmark.get("ok")), details

    def _score(self, details: Mapping[str, Any], proposal: PatchProposal) -> float:
        """Retourne le score du benchmark indépendant, jamais un proxy d’activité."""
        if (
            details.get("compile_returncode") != 0
            or details.get("test_returncode") != 0
            or details.get("benchmark_returncode") != 0
        ):
            return 0.0
        score = details.get("benchmark_score")
        return round(float(score), 6) if isinstance(score, (int, float)) else 0.0

    def _write_report(self, report: Mapping[str, Any]) -> None:
        self.report_filename.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def run_cycle(
        self,
        *,
        feedback: Mapping[str, Any],
        autonomy: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Propose puis teste un patch; la promotion remplace uniquement les fichiers autorisés."""
        cycle_id = f"self-mod-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}"
        if os.getenv("SELF_MODIFICATION_ENABLED", "true").lower() != "true":
            report = {"cycle_id": cycle_id, "decision": "DISABLED", "created_at": self._now()}
            self._write_report(report)
            return report

        sources = self._read_sources()
        backlog = self._load_backlog()
        attempts: list[dict[str, Any]] = []
        proposal: PatchProposal | None = None
        provider = "MODEL_UNAVAILABLE"
        selected_target: str | None = None
        last_error = "MODEL_UNAVAILABLE"

        for target_file in self._ordered_targets(sources)[: self.max_targets_per_cycle]:
            for attempt_index, output_tokens in enumerate(self.retry_output_tokens):
                compact = attempt_index > 0
                prompt = self._build_prompt(
                    sources,
                    feedback,
                    autonomy,
                    target_file=target_file,
                    compact=compact,
                    backlog=backlog,
                )
                raw, provider = self._call_provider(prompt, output_tokens=output_tokens)
                attempt = {
                    "target_file": target_file,
                    "attempt": attempt_index + 1,
                    "compact": compact,
                    "prompt_chars": len(prompt),
                    "output_tokens": output_tokens,
                    "provider": provider,
                }
                if self._last_provider_diagnostic:
                    attempt["provider_diagnostic"] = dict(self._last_provider_diagnostic)
                attempts.append(attempt)
                if raw is None:
                    last_error = provider
                    if "HTTP_413" in provider:
                        continue
                    if "HTTP_400" in provider and (os.getenv("SELF_MODIFICATION_PROVIDER") or "auto").lower() == "auto":
                        diagnostic_provider = attempt.get("provider_diagnostic", {}).get("provider")
                        if isinstance(diagnostic_provider, str) and diagnostic_provider:
                            self._set_provider_cooldown(diagnostic_provider)
                        if attempt_index < len(self.retry_output_tokens) - 1:
                            continue
                    auto_fallback_statuses = ("HTTP_401", "HTTP_403", "HTTP_404", "HTTP_410", "HTTP_422")
                    if (
                        (os.getenv("SELF_MODIFICATION_PROVIDER") or "auto").lower() == "auto"
                        and provider.startswith("PROVIDER_ERROR:")
                        and any(status in provider for status in auto_fallback_statuses)
                    ):
                        diagnostic_provider = attempt.get("provider_diagnostic", {}).get("provider")
                        if isinstance(diagnostic_provider, str) and diagnostic_provider:
                            self._set_provider_cooldown(diagnostic_provider)
                        if attempt_index < len(self.retry_output_tokens) - 1:
                            continue
                    if (
                        (os.getenv("SELF_MODIFICATION_PROVIDER") or "auto").lower() == "auto"
                        and (
                            provider.startswith(("PROVIDER_ERROR:", "PROVIDER_COOLDOWN:", "EMPTY_"))
                        )
                        and attempt_index < len(self.retry_output_tokens) - 1
                    ):
                        if provider.startswith("EMPTY_"):
                            empty_provider = provider.removeprefix("EMPTY_").split("_", 1)[0].lower()
                            self._set_provider_cooldown(empty_provider)
                        continue
                    break
                try:
                    candidate = self._parse_proposal(raw)
                except ValueError as exc:
                    attempt["parse_error"] = str(exc)[:500]
                    last_error = "INVALID_MODEL_JSON"
                    repair_allowed = provider == "CLOUDFLARE" and attempt_index == 0 and len(raw) <= 12000
                    if repair_allowed:
                        repaired_raw, repair_provider = self._call_provider(
                            self._build_json_repair_prompt(raw, str(exc)),
                            output_tokens=min(2048, output_tokens),
                        )
                        attempt["repair_provider"] = repair_provider
                        if repaired_raw:
                            try:
                                candidate = self._parse_proposal(repaired_raw)
                                attempt["json_repaired"] = True
                            except ValueError as repair_error:
                                attempt["repair_error"] = str(repair_error)[:500]
                                candidate = None
                        if candidate is not None:
                            valid_structure, structure_reason = self._validate_structure(candidate)
                            if not valid_structure:
                                attempt["structure_reason"] = structure_reason
                                last_error = structure_reason
                                if structure_reason == "NO_CHANGE_PROPOSED":
                                    break
                                report = {
                                    "cycle_id": cycle_id,
                                    "decision": "REJECTED",
                                    "provider": provider,
                                    "reason": structure_reason,
                                    "attempts": attempts,
                                    "created_at": self._now(),
                                }
                                self._write_report(report)
                                return report
                            proposal = candidate
                            selected_target = target_file
                            break
                    # Une réponse non structurée rend ce fournisseur impropre à
                    # cette série de tentatives; en mode auto, le prochain essai
                    # peut basculer vers le fournisseur suivant sans attendre le
                    # prochain runner éphémère.
                    if (os.getenv("SELF_MODIFICATION_PROVIDER") or "auto").lower() == "auto" and provider:
                        self._set_provider_cooldown(provider)
                    if attempt_index < len(self.retry_output_tokens) - 1:
                        continue
                    break
                valid_structure, structure_reason = self._validate_structure(candidate)
                if not valid_structure:
                    attempt["structure_reason"] = structure_reason
                    last_error = structure_reason
                    if structure_reason == "NO_CHANGE_PROPOSED":
                        break
                    report = {
                        "cycle_id": cycle_id,
                        "decision": "REJECTED",
                        "provider": provider,
                        "reason": structure_reason,
                        "attempts": attempts,
                        "created_at": self._now(),
                    }
                    self._write_report(report)
                    return report
                proposal = candidate
                selected_target = target_file
                break
            if proposal is not None:
                break

        if proposal is None:
            if last_error == "MODEL_UNAVAILABLE":
                decision = "MODEL_UNAVAILABLE"
            elif last_error == "NO_CHANGE_PROPOSED":
                decision = "NO_CHANGE_PROPOSED"
            else:
                decision = "PROVIDER_ERROR"
            report = {
                "cycle_id": cycle_id,
                "decision": decision,
                "provider": provider,
                "reason": "Aucun fournisseur configuré" if decision == "MODEL_UNAVAILABLE" else last_error,
                "attempts": attempts,
                "created_at": self._now(),
            }
            self._write_report(report)
            return report

        try:
            baseline_benchmark = self._run_independent_benchmark(self.root)
            if not baseline_benchmark.get("ok"):
                report = {
                    "cycle_id": cycle_id,
                    "decision": "REJECTED",
                    "provider": provider,
                    "reason": "BASELINE_BENCHMARK_UNAVAILABLE",
                    "baseline_benchmark": baseline_benchmark,
                    "attempts": attempts,
                    "created_at": self._now(),
                }
                self._write_report(report)
                return report
            baseline_score = float(baseline_benchmark["score"])
            sanitized_files = {
                path: self._sanitize_candidate_content(content)
                for path, content in proposal.files.items()
            }
            proposal = PatchProposal(
                hypothesis=proposal.hypothesis,
                files=sanitized_files,
                expected_gain=proposal.expected_gain,
            )
            repair_attempts: list[dict[str, Any]] = []
            with tempfile.TemporaryDirectory(prefix="sentinel-candidate-") as directory:
                candidate_root = Path(directory)
                shutil.copytree(self.root, candidate_root, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"))
                for path, content in proposal.files.items():
                    destination = candidate_root / path
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_text(content, encoding="utf-8")
                passed, test_details = self._run_candidate_tests(candidate_root, proposal.files)
                score = self._score(test_details, proposal)
                test_details["baseline_benchmark_score"] = baseline_score
                test_details["measured_gain"] = round(score - baseline_score, 6)
                if not passed:
                    proposal, test_details, score, repair_attempts = self._repair_candidate(
                        proposal=proposal,
                        candidate_root=candidate_root,
                        baseline_score=baseline_score,
                        test_details=test_details,
                        current_provider=provider,
                    )
                    passed = (
                        test_details.get("compile_returncode") == 0
                        and test_details.get("test_returncode") == 0
                        and test_details.get("benchmark_returncode") == 0
                    )

            if not passed or score <= baseline_score:
                reason = "AUTO_REPAIR_EXHAUSTED" if repair_attempts else "NO_MEASURABLE_GAIN"
                error_output = "\n".join(
                    str(test_details.get(name, ""))
                    for name in ("compile_output", "test_output", "benchmark_output")
                    if test_details.get(name)
                )
                self.proposal_store.record_failure(
                    cycle_id=cycle_id,
                    reason=reason,
                    error_output=error_output,
                    repair_attempts=len(repair_attempts),
                    report={
                        "decision": "REJECTED",
                        "baseline_score": baseline_score,
                        "candidate_score": score,
                        "repair_attempts": repair_attempts,
                    },
                )
                self._record_backlog(
                    category="failed_candidate",
                    reason=reason,
                    evidence={
                        "baseline_score": baseline_score,
                        "candidate_score": score,
                        "repair_attempts": len(repair_attempts),
                    },
                )
                report = {
                    "cycle_id": cycle_id,
                    "decision": "REJECTED",
                    "provider": provider,
                    "hypothesis": proposal.hypothesis,
                    "expected_gain": proposal.expected_gain,
                    "baseline_score": baseline_score,
                    "candidate_score": score,
                    "target_file": selected_target,
                    "attempts": attempts,
                    "tests": test_details,
                    "repair_attempts": repair_attempts,
                    "created_at": self._now(),
                }
                self._write_report(report)
                return report

            proposal_metadata = self.proposal_store.create_proposal(
                cycle_id=cycle_id,
                baseline_score=baseline_score,
                candidate_score=score,
                repair_attempts=len(repair_attempts),
                files=proposal.files,
                report={
                    "hypothesis": proposal.hypothesis,
                    "expected_gain": proposal.expected_gain,
                    "provider": provider,
                    "tests": test_details,
                },
            )
            proposal_id = proposal_metadata["proposal_id"]
            SentinelNotifier().notify_proposal(
                proposal_id=proposal_id,
                skill=proposal.hypothesis,
                files=sorted(proposal.files),
                baseline_score=baseline_score,
                candidate_score=score,
                repair_attempts=len(repair_attempts),
            )
            report = {
                "cycle_id": cycle_id,
                "decision": "PENDING_APPROVAL",
                "provider": provider,
                "hypothesis": proposal.hypothesis,
                "expected_gain": proposal.expected_gain,
                "baseline_score": baseline_score,
                "candidate_score": score,
                "changed_files": sorted(proposal.files),
                "target_file": selected_target,
                "attempts": attempts,
                "tests": test_details,
                "repair_attempts": repair_attempts,
                "proposal_id": proposal_id,
                "created_at": self._now(),
            }
            self._write_report(report)
            return report
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            report = {"cycle_id": cycle_id, "decision": "REJECTED", "provider": provider, "reason": str(exc)[:1000], "created_at": self._now()}
            self._write_report(report)
            return report
