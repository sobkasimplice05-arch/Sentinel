#!/usr/bin/env python3
import os
import subprocess
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from artifact_paths import report_path
from agent_general_kernel import GeneralAgentKernel
from ai_matrix import AIMatrix
from autonomy_kernel import AutonomyKernel
from data_collector import DataCollector
from evolution_guard import EvolutionGuard
from evolution_lab import EvolutionLab
from feedback_learning import AdaptiveFeedback
from learning_engine import LearningEngine
from memory_manager import SentinelMemory
from notifier import SentinelNotifier
from provider_diagnostics import run_provider_diagnostic
from self_modification import SelfModificationEngine
from sentinel_janitor import SentinelJanitor
from source_evolution_curriculum import run_source_evolution_curriculum
from transfer_benchmark import run_transfer_benchmark


class SentinelV3Core:
    """Cycle v3 : observer, mémoire, feedback et persistance contrôlée."""

    def __init__(self):
        logger.info("🌐 Centralisation du Noyau Distribué Sentinel v3.1...")
        self.collector = DataCollector()
        self.engine = LearningEngine()
        self.memory = SentinelMemory()
        self.feedback = AdaptiveFeedback()
        self.autonomy = AutonomyKernel()
        self.agent_general = GeneralAgentKernel()
        self.self_modifier = SelfModificationEngine()
        self.notifier = SentinelNotifier()
        self.ai = AIMatrix()
        self.guard = EvolutionGuard()
        self.evolution_lab = EvolutionLab(repo_dir=".")
        self.janitor = SentinelJanitor()

    def commit_memory(
        self,
        include_self_modification_report: bool = False,
        include_source_evolution_report: bool = False,
        include_self_modification_code: bool = False,
        include_source_evolution_code: bool = False,
        include_runtime_state: bool = True,
        evolution_candidate_branch: str = "",
    ) -> bool:
        """Persiste les preuves et les patches approuvés; aucun force-push."""
        tracked_files = ["artifacts/reports/self_modification_provider_cooldown.json"]
        if include_runtime_state:
            tracked_files = [
                "sentinel_memory.db",
                "src/core/circular_memory.json",
                "artifacts/reports/sentinel_real_web_discoveries.json",
                "artifacts/reports/sentinel_learning_state.json",
                "artifacts/reports/feedback_report.json",
                "artifacts/reports/sentinel_autonomy_state.json",
                "artifacts/reports/sentinel_autonomy_report.json",
                "artifacts/reports/agent_general_state.json",
                "artifacts/reports/agent_general_report.json",
                "artifacts/reports/transfer_benchmark_report.json",
                "artifacts/reports/evolution_lab_report.json",
                "artifacts/reports/provider_learning_report.json",
                *tracked_files,
            ]
        if include_self_modification_report:
            tracked_files.append("artifacts/reports/self_modification_report.json")
        if include_self_modification_code:
            tracked_files.extend(
                [
                    "learning_engine.py",
                    "feedback_learning.py",
                    "autonomy_kernel.py",
                ]
            )
        if include_source_evolution_report:
            tracked_files.append("artifacts/reports/source_evolution_report.json")
        if include_source_evolution_code:
            tracked_files.append("provider_diagnostics.py")
        try:
            subprocess.run(
                ["git", "config", "user.email", "sentinel-v3@evolution.ai"],
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Sentinel-V3-Core"],
                check=True,
            )
            subprocess.run(["git", "add", *tracked_files], check=True)
            if subprocess.run(["git", "diff", "--cached", "--quiet"], check=False).returncode == 0:
                logger.info("ℹ️ Aucun nouvel artefact à promouvoir; pas de commit artificiel.")
                return True

            timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            subprocess.run(
                ["git", "commit", "-m", f"🧬 FEEDBACK: cycle adaptatif vérifié {timestamp}"],
                check=True,
            )
            code_candidate = include_self_modification_code or include_source_evolution_code
            allow_direct_main = os.getenv("SENTINEL_ALLOW_DIRECT_MAIN_PUSH", "false").lower() == "true"
            if code_candidate and not allow_direct_main:
                branch_name = evolution_candidate_branch or ("evolution-lab/" + timestamp.replace(":", "").replace("-", ""))
                subprocess.run(["git", "push", "origin", f"HEAD:refs/heads/{branch_name}"], check=True)
                pending = getattr(self, "_pending_evolution_cycle", {})
                if pending and pending.get("cycle_id"):
                    candidate_commit = subprocess.run(
                        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
                    ).stdout.strip()
                    self.evolution_lab.mark_commit(
                        cycle_id=str(pending["cycle_id"]),
                        candidate_commit=candidate_commit,
                        candidate_branch=branch_name,
                        evidence={
                            "verified_code_promotion": True,
                            "restart_required": True,
                            "candidate_commit": candidate_commit,
                        },
                    )
                    self.evolution_lab.record_checkpoint(
                        cycle_id=str(pending["cycle_id"]),
                        kind="candidate_commit",
                        status="awaiting_review",
                        objective=str(pending.get("objective") or ""),
                        commit_sha=candidate_commit,
                        branch=branch_name,
                        baseline_score=pending.get("baseline_score"),
                        candidate_score=pending.get("candidate_score"),
                        measurable_gain=True,
                        evidence={"restart_required": True, "candidate_branch": branch_name},
                    )
                    subprocess.run(["git", "add", "sentinel_memory.db"], check=True)
                    if subprocess.run(["git", "diff", "--cached", "--quiet"], check=False).returncode != 0:
                        subprocess.run(
                            ["git", "commit", "-m", f"🧬 EVOLUTION LAB: receipt for {pending['cycle_id']}"],
                            check=True,
                        )
                        subprocess.run(["git", "push", "origin", f"HEAD:refs/heads/{branch_name}"], check=True)
                logger.info(
                    "✅ Preuves de code poussées vers %s; aucune auto-promotion directe sur main.",
                    branch_name,
                )
            else:
                subprocess.run(["git", "push", "origin", "main"], check=True)
                logger.info("✅ Preuves du cycle poussées sur main sans écrasement d'historique.")
            return True
        except subprocess.CalledProcessError as exc:
            logger.error(f"❌ Persistance Git échouée: {exc}")
            return False

    def run_cycle(self) -> bool:
        logger.info("⚡ Début du cycle d'apprentissage et de feedback...")
        try:
            reconciliation = self.evolution_lab.reconcile_pending()
            if reconciliation.get("absorbed") or reconciliation.get("pending"):
                logger.info(
                    "🧬 Réconciliation Evolution Lab: absorbées=%s, en_attente=%s, branche=%s",
                    reconciliation.get("absorbed", 0),
                    reconciliation.get("pending", 0),
                    reconciliation.get("observed_branch", ""),
                )
            self.janitor.purge_old_backups()
            raw_data = self.collector.fetch_all()
            active_sources = ", ".join(raw_data.keys()) if raw_data else "Aucune"

            # La décision API reste volontairement compatible avec la configuration actuelle.
            # Elle ne devient pas une mutation tant qu'aucun patch n'est généré et mesuré.
            preliminary_report: dict[str, Any] = self.engine.evaluate_threats(raw_data, self.feedback.policy)
            ai_decision = self.ai.consult_brain(preliminary_report)
            preliminary_report["intelligence_score"] = ai_decision.get("confidence", 0)
            preliminary_report["ai_source"] = ai_decision.get("source", "unknown")
            preliminary_report["decision_status"] = ai_decision.get("decision", "unknown")
            transfer_report = run_transfer_benchmark()
            preliminary_report["transfer_benchmark"] = transfer_report

            feedback_report = self.feedback.run_cycle(raw_data, preliminary_report, ai_decision)
            feedback_decision = feedback_report["decision"]
            preliminary_report["feedback_decision"] = feedback_decision
            preliminary_report["feedback_cycle_id"] = feedback_report["cycle_id"]
            preliminary_report["observation_hash"] = feedback_report["observation_hash"]
            preliminary_report["baseline_score"] = feedback_report["baseline_score"]
            preliminary_report["candidate_score"] = feedback_report["candidate_score"]

            autonomy_report = self.autonomy.advance(
                cycle_id=feedback_report["cycle_id"],
                observation_hash=feedback_report["observation_hash"],
                decision=feedback_decision,
                baseline_score=feedback_report["baseline_score"],
                candidate_score=feedback_report["candidate_score"],
                source_count=len(raw_data),
                feedback_report=feedback_report,
            )
            preliminary_report["autonomy_mode"] = autonomy_report["autonomy_mode"]
            preliminary_report["autonomy_cycle_number"] = autonomy_report["cycle_number"]
            preliminary_report["next_actions"] = autonomy_report["next_actions"]
            preliminary_report["strategy"] = autonomy_report["strategy"]
            autonomy_report["recurring_error_patterns"] = self.evolution_lab.pattern_digest(limit=8)
            preliminary_report["recurring_error_patterns"] = autonomy_report["recurring_error_patterns"]

            objective = self.agent_general.select_objective(raw_data.keys())
            evolution_transaction = self.evolution_lab.start_transaction(
                cycle_id=feedback_report["cycle_id"],
                objective=str(objective.get("title", "autonomous self-improvement")),
                observation_hash=feedback_report["observation_hash"],
                candidate_branch="",
            )
            preliminary_report["evolution_transaction"] = evolution_transaction
            capabilities = list(self.autonomy.state.get("capabilities", []))
            capabilities.append("source_modification")
            agent_plan = self.agent_general.build_plan(objective, capabilities)

            self_modification_report = self.self_modifier.run_cycle(
                feedback=feedback_report,
                autonomy=autonomy_report,
            )
            preliminary_report["self_modification"] = self_modification_report
            self_modification_decision = self_modification_report["decision"]

            source_evolution_report = run_source_evolution_curriculum()
            source_evolution_decision = source_evolution_report["decision"]
            preliminary_report["source_evolution"] = source_evolution_report

            evolution_lab_report = self.evolution_lab.record_cycle(
                cycle_id=feedback_report["cycle_id"],
                observation_hash=feedback_report["observation_hash"],
                feedback_report=feedback_report,
                self_modification_report=self_modification_report,
                source_evolution_report=source_evolution_report,
            )
            preliminary_report["evolution_lab"] = evolution_lab_report

            experiment_by_kind = {
                item.get("kind"): item
                for item in evolution_lab_report.get("experiments", [])
                if isinstance(item, dict)
            }
            verified_self_modification = bool(
                (experiment_by_kind.get("self_modification") or {}).get("code_promotion_verified")
            )
            verified_source_evolution = bool(
                (experiment_by_kind.get("source_evolution") or {}).get("code_promotion_verified")
            )
            preliminary_report["evolution_lab_verification"] = {
                "self_modification": verified_self_modification,
                "source_evolution": verified_source_evolution,
            }
            provider_learning = run_provider_diagnostic(self_modification_report)
            existing_skill = self.agent_general.get_skill(provider_learning["skill_name"])
            provider_learning_new = False
            if existing_skill and existing_skill.get("status") == "PROMOTED":
                provider_transfer = {
                    "decision": "ALREADY_PROMOTED",
                    "skill": existing_skill,
                    "transfer_score": existing_skill.get("transfer_score"),
                }
            else:
                provider_transfer = self.agent_general.evaluate_transfer(
                    provider_learning["skill_name"],
                    provider_learning["transfer_variants"],
                    baseline=0.65,
                )
                provider_learning_new = provider_transfer["decision"] == "PROMOTED"
            provider_learning["transfer"] = provider_transfer
            provider_learning["new_learning"] = provider_learning_new
            provider_learning["status"] = provider_transfer["decision"]
            with report_path("provider_learning_report.json").open("w", encoding="utf-8") as handle:
                import json
                json.dump(provider_learning, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            preliminary_report["provider_learning"] = provider_learning

            agent_general_report = self.agent_general.record_cycle(
                objective=objective,
                plan=agent_plan,
                observation_hash=feedback_report["observation_hash"],
                feedback=feedback_report,
                self_modification=self_modification_report,
                skill_learning={
                    "status": provider_transfer["decision"],
                    "transfer_status": "VERIFIED" if provider_transfer.get("decision") in {"PROMOTED", "ALREADY_PROMOTED"} else "REJECTED",
                    "note": "Compétence de diagnostic fournisseur promue après trois variantes déterministes distinctes.",
                    "skill": provider_transfer.get("skill"),
                    "diagnostic": provider_learning["observed_diagnostic"],
                },
            )
            preliminary_report["agent_general"] = agent_general_report

            verified_code_promotion = any(
                item.get("code_promotion_verified")
                for item in evolution_lab_report.get("experiments", [])
            )
            verified_experiment = next(
                (item for item in evolution_lab_report.get("experiments", [])
                 if isinstance(item, dict) and item.get("code_promotion_verified")),
                {},
            )
            self._pending_evolution_cycle = {
                "cycle_id": feedback_report["cycle_id"],
                "objective": str(objective.get("title", "")),
                "baseline_score": verified_experiment.get("baseline_score"),
                "candidate_score": verified_experiment.get("candidate_score"),
            } if verified_code_promotion else {}
            meaningful_learning = (
                feedback_decision == "PROMOTED"
                or provider_learning_new
                or verified_code_promotion
            )
            if not verified_code_promotion:
                terminal_status = (
                    "blocked"
                    if self_modification_decision in {"MODEL_UNAVAILABLE", "PROVIDER_ERROR", "PROVIDER_COOLDOWN:all"}
                    else "no_op"
                )
                self.evolution_lab.finish_transaction(
                    cycle_id=feedback_report["cycle_id"],
                    status=terminal_status,
                    outcome="no_code_absorbed",
                    evidence={
                        "policy_decision": feedback_decision,
                        "self_modification_decision": self_modification_decision,
                        "source_evolution_decision": source_evolution_decision,
                    },
                )
                self.evolution_lab.record_checkpoint(
                    cycle_id=feedback_report["cycle_id"],
                    kind="cycle_outcome",
                    status="no_code_absorbed",
                    objective=str(objective.get("title", "")),
                    baseline_score=feedback_report.get("baseline_score"),
                    candidate_score=feedback_report.get("candidate_score"),
                    measurable_gain=False,
                    evidence={
                        "verified_code_promotion": False,
                        "policy_decision": feedback_decision,
                        "self_modification_decision": self_modification_decision,
                        "source_evolution_decision": source_evolution_decision,
                    },
                )
            if meaningful_learning:
                self.memory.save_learning(
                    mutation_id=(
                        "SOURCE_EVOLUTION_PROMOTED"
                        if verified_code_promotion
                        else "PROVIDER_DIAGNOSTIC_PROMOTED" if provider_learning_new else feedback_decision
                    ),
                    success=True,
                    learnings_dict=preliminary_report,
                )
                persisted = self.commit_memory(
                    include_self_modification_report=self_modification_decision in {"PROMOTED", "REJECTED"},
                    include_source_evolution_report=True,
                    include_self_modification_code=verified_self_modification,
                    include_source_evolution_code=verified_source_evolution,
                )
                if not persisted:
                    return False
            elif autonomy_report["should_persist"]:
                # Heartbeat stratégique périodique : la mémoire longue durée
                # est conservée sans fabriquer un faux succès de mutation.
                persisted = self.commit_memory(
                    include_self_modification_report=self_modification_decision in {"PROMOTED", "REJECTED"},
                    include_source_evolution_report=True,
                    include_self_modification_code=verified_self_modification,
                    include_source_evolution_code=verified_source_evolution,
                )
                if not persisted:
                    return False
            elif self_modification_decision in {"PROMOTED", "REJECTED"}:
                persisted = self.commit_memory(
                    include_self_modification_report=True,
                    include_self_modification_code=verified_self_modification,
                    include_source_evolution_report=True,
                    include_source_evolution_code=verified_source_evolution,
                )
                if not persisted:
                    return False
            elif self_modification_decision == "PROVIDER_ERROR":
                # Persiste uniquement les preuves nouvelles, notamment le fichier
                # de cooldown, sans republier un rapport de mutation obsolète.
                persisted = self.commit_memory(
                    include_self_modification_report=False,
                    include_runtime_state=False,
                )
                if not persisted:
                    return False
            else:
                logger.info("ℹ️ Observation déjà connue: aucun faux apprentissage ni commit généré.")

            logger.info(
                f"✅ Cycle: sources={active_sources}; décision={feedback_decision}; "
                f"baseline={feedback_report['baseline_score']}; "
                f"candidat={feedback_report['candidate_score']}; "
                f"prochaines_actions={autonomy_report['next_actions']}; "
                f"auto_code={self_modification_decision}; "
                f"objectif={objective['title']}"
            )
            return True
        except Exception as exc:  # noqa: BLE001 - le cycle doit toujours retourner un échec contrôlé
            logger.exception(f"❌ CYCLE FAILED: {exc}")
            return False


if __name__ == "__main__":
    sentinel = SentinelV3Core()
    raise SystemExit(0 if sentinel.run_cycle() else 1)
