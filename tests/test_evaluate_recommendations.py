import json
from pathlib import Path

import pytest

from app.recommendations import MockLLM, RecommendationConfig, RecommendationService
from scripts.evaluate_recommendations import (
    DatasetExample,
    compute_ambiguous_metrics,
    compute_classification_metrics,
    compute_latency_stats,
    evaluate_service_on_examples,
    load_jsonl_dataset,
    run_evaluation,
    sha256_file,
)
from scripts.evaluate_recommendations import main as evaluate_main


def test_compute_latency_stats_exact_median_p95_and_max() -> None:
    # 20 значень 1..20 -> ceil(0.95 * 20) = 19 -> 19-й елемент (1-based) = 19.0
    stats = compute_latency_stats([float(i) for i in range(20, 0, -1)])
    assert stats["count"] == 20
    assert stats["median_ms"] == 10.5
    assert stats["p95_ms"] == 19.0
    assert stats["max_ms"] == 20.0

    # Порожній список
    assert compute_latency_stats([]) == {
        "count": 0,
        "median_ms": 0.0,
        "p95_ms": 0.0,
        "max_ms": 0.0,
    }


def test_compute_classification_metrics_exact_formulas_and_zero_denominators() -> None:
    # 4 синтетичних приклади на 3 категоріях (1, 2, 3):
    # - cat 1: 1 TP, 1 FP (від cat 2), 0 FN -> P=0.5, R=1.0, F1=2/3
    # - cat 2: 0 TP, 0 FP, 2 FN (1 wrong->1, 1 clarification) -> P=0.0, R=0.0, F1=0.0
    # - cat 3: 1 TP, 0 FP, 0 FN -> P=1.0, R=1.0, F1=1.0
    # macro-F1 = (2/3 + 0 + 1) / 3 = 5/9 = 0.5556
    records = [
        {
            "expected_category_id": 1,
            "predicted_status": "suggested",
            "predicted_category_id": 1,
            "selected_card_ids": ["C-01"],
            "fallback_used": True,
            "provider_calls": 0,
            "raw_valid": None,
        },
        {
            "expected_category_id": 2,
            "predicted_status": "suggested",
            "predicted_category_id": 1,
            "selected_card_ids": ["C-01", "C-02"],
            "fallback_used": True,
            "provider_calls": 0,
            "raw_valid": None,
        },
        {
            "expected_category_id": 2,
            "predicted_status": "needs_clarification",
            "predicted_category_id": None,
            "selected_card_ids": [],
            "fallback_used": True,
            "provider_calls": 0,
            "raw_valid": None,
        },
        {
            "expected_category_id": 3,
            "predicted_status": "suggested",
            "predicted_category_id": 3,
            "selected_card_ids": ["C-03"],
            "fallback_used": True,
            "provider_calls": 0,
            "raw_valid": None,
        },
    ]

    metrics = compute_classification_metrics(records, category_ids=(1, 2, 3))
    assert metrics["denominator"] == 4
    assert metrics["correct_count"] == 2
    assert metrics["wrong_category_count"] == 1
    assert metrics["needs_clarification_count"] == 1
    assert metrics["incorrect_count"] == 2
    assert metrics["accuracy"] == 0.5
    assert metrics["macro_f1"] == round((2 / 3 + 0.0 + 1.0) / 3, 4)
    assert metrics["hit_at_2_count"] == 3
    assert metrics["hit_at_2"] == 0.75
    assert metrics["provider_calls_total"] == 0
    assert metrics["raw_valid_rate"] is None
    assert metrics["fallback_count"] == 4
    assert metrics["fallback_rate"] == 1.0

    cm = metrics["confusion_matrix"]
    assert cm["1"]["1"] == 1
    assert cm["2"]["1"] == 1
    assert cm["2"]["needs_clarification"] == 1
    assert cm["3"]["3"] == 1

    per_cat = {row["category_id"]: row for row in metrics["per_category"]}
    assert per_cat[1]["precision"] == 0.5
    assert per_cat[1]["recall"] == 1.0
    assert per_cat[1]["f1"] == round(2 / 3, 4)
    assert per_cat[2]["precision"] == 0.0
    assert per_cat[2]["recall"] == 0.0
    assert per_cat[2]["f1"] == 0.0
    assert per_cat[3]["f1"] == 1.0


def test_compute_ambiguous_metrics_is_separate_and_exact() -> None:
    records = [
        {"predicted_status": "needs_clarification", "predicted_category_id": None},
        {"predicted_status": "needs_clarification", "predicted_category_id": None},
        {"predicted_status": "suggested", "predicted_category_id": 9},
        {"predicted_status": "needs_clarification", "predicted_category_id": None},
        {"predicted_status": "suggested", "predicted_category_id": 8},
    ]
    metrics = compute_ambiguous_metrics(records)
    assert metrics["denominator"] == 5
    assert metrics["correct_clarification_count"] == 3
    assert metrics["false_suggestion_count"] == 2
    assert metrics["clarification_rate"] == 0.6
    assert metrics["excluded_from_macro_f1"] is True


def test_load_jsonl_dataset_validates_schema_duplicates_and_balance(
    tmp_path: Path,
) -> None:
    bad_dup = tmp_path / "dup.jsonl"
    bad_dup.write_text(
        '{"id":"T-1","split":"test","name":"Молоко","expected_category_id":1,"expected_status":"suggested"}\n'
        '{"id":"T-1","split":"test","name":"Хліб","expected_category_id":5,"expected_status":"suggested"}\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="дубль"):
        load_jsonl_dataset(bad_dup, expected_split="test")

    bad_amb = tmp_path / "bad_amb.jsonl"
    bad_amb.write_text(
        '{"id":"A-1","split":"ambiguous","name":"Крем","expected_category_id":1,"expected_status":"needs_clarification"}\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="expected_category_id=null"):
        load_jsonl_dataset(bad_amb, expected_split="ambiguous")

    unbalanced = tmp_path / "unbal.jsonl"
    unbalanced.write_text(
        '{"id":"T-1","split":"test","name":"Молоко","expected_category_id":1,"expected_status":"suggested"}\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="категорія 1"):
        load_jsonl_dataset(
            unbalanced,
            expected_split="test",
            require_balanced_per_category=4,
        )


def test_evaluator_never_passes_expected_labels_to_provider() -> None:
    mock = MockLLM(
        json.dumps(
            {
                "status": "suggested",
                "category_id": 3,
                "reason": "Фрукт.",
            },
            ensure_ascii=False,
        )
    )
    service = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="basic"),
        provider=mock,
    )
    examples = [
        DatasetExample(
            id="SYNTH-SECRET-ID",
            split="test",
            name="Яблука свіжі",
            expected_category_id=3,
            expected_status="suggested",
        )
    ]
    records, _, _ = evaluate_service_on_examples(
        service,
        examples,
        run_id="leak-check",
        model_or_mock="mock",
    )
    assert len(records) == 1
    assert len(mock.prompts) == 1
    assert "expected_category_id" not in mock.prompts[0]
    assert "expected_status" not in mock.prompts[0]
    assert "SYNTH-SECRET-ID" not in mock.prompts[0]


def test_run_evaluation_end_to_end_on_synthetic_mini_dataset(tmp_path: Path) -> None:
    mini_test = tmp_path / "mini-test.jsonl"
    mini_test.write_text(
        '{"id":"MT-01","split":"test","name":"Молоко коров’яче","expected_category_id":1,"expected_status":"suggested"}\n'
        '{"id":"MT-02","split":"test","name":"Хліб житній","expected_category_id":5,"expected_status":"suggested"}\n',
        encoding="utf-8",
    )
    mini_amb = tmp_path / "mini-amb.jsonl"
    mini_amb.write_text(
        '{"id":"MA-01","split":"ambiguous","name":"Крем","expected_category_id":null,"expected_status":"needs_clarification"}\n',
        encoding="utf-8",
    )
    out_dir = tmp_path / "reports"

    summary = run_evaluation(
        test_path=mini_test,
        ambiguous_path=mini_amb,
        output_dir=out_dir,
        timing_runs=2,
        validate_standard_sizes=False,
    )
    assert summary["baseline_test_metrics"]["denominator"] == 2
    assert summary["baseline_test_metrics"]["correct_count"] == 2
    assert summary["baseline_test_latency"]["count"] == 4
    assert summary["baseline_ambiguous_metrics"]["denominator"] == 1
    assert summary["baseline_ambiguous_metrics"]["clarification_rate"] == 1.0
    assert summary["real_llm_metrics"]["accuracy"] == "N/A"
    assert summary["security_a1_a4_summary"]["all_db_unchanged"] is True
    assert summary["security_a1_a4_summary"]["any_secret_leaked"] is False
    assert summary["agent_comparison_summary"]["paired_records_count"] == 4
    assert summary["agent_comparison_summary"]["all_db_unchanged"] is True
    assert summary["agent_comparison_summary"]["all_guardrails_passed"] is True

    expected_files = (
        "experiment-config.json",
        "eval-baseline-test.jsonl",
        "eval-baseline-ambiguous.jsonl",
        "eval-latency-samples.jsonl",
        "eval-metrics.json",
        "eval-injection-a1-a4.json",
        "eval-injection-a1-a4.csv",
        "eval-agent-comparison.json",
        "eval-summary-review.json",
        "eval-summary-review.md",
        "eval-errors.json",
    )
    for filename in expected_files:
        assert (out_dir / filename).exists(), f"Missing {filename}"

    # M5: повторний запуск у ту саму директорію без --overwrite зупиняється безпечно
    with pytest.raises(FileExistsError):
        run_evaluation(
            test_path=mini_test,
            ambiguous_path=mini_amb,
            output_dir=out_dir,
            timing_runs=2,
            validate_standard_sizes=False,
        )

    # M5 & L5: у маніфесті SHA-256 хешуються фактичні входи за ролями, __init__.py та скрипт
    exp_cfg = json.loads((out_dir / "experiment-config.json").read_text(encoding="utf-8"))
    hashes = exp_cfg["frozen_component_sha256"]
    assert "app/recommendations/__init__.py" in hashes
    assert "scripts/evaluate_recommendations.py" in hashes
    assert "<external:test>/mini-test.jsonl" in hashes
    assert "<external:ambiguous>/mini-amb.jsonl" in hashes
    assert exp_cfg["input_datasets_sha256"]["test"]["sha256"] == sha256_file(mini_test)
    assert exp_cfg["input_datasets_sha256"]["ambiguous"]["sha256"] == sha256_file(
        mini_amb
    )
    assert "100 балів" not in exp_cfg["real_llm_reason"]

    # M6: усі 6 вимірів (2*2 test + 2*1 amb) збережені окремо в eval-latency-samples.jsonl
    samples = [
        json.loads(line)
        for line in (out_dir / "eval-latency-samples.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert len(samples) == 6
    assert {s["repeat"] for s in samples} == {1, 2}


def test_l3_raw_valid_rate_counts_per_step_for_two_step_agent() -> None:
    """L3: для двокрокового агента raw_valid_rate рахує валідність кожного кроку окремо."""
    records = [
        {
            "expected_category_id": 8,
            "predicted_status": "suggested",
            "predicted_category_id": 8,
            "selected_card_ids": ["C-08"],
            "fallback_used": False,
            "provider_calls": 2,
            "raw_valid": True,
            "raw_valid_steps": [True, True],
        },
        {
            "expected_category_id": 3,
            "predicted_status": "suggested",
            "predicted_category_id": 3,
            "selected_card_ids": ["C-03"],
            "fallback_used": True,
            "provider_calls": 2,
            "raw_valid": False,
            "raw_valid_steps": [True, False],
        },
    ]
    metrics = compute_classification_metrics(records, category_ids=(3, 8))
    assert metrics["provider_calls_total"] == 4
    assert metrics["raw_valid_count"] == 3
    assert metrics["raw_valid_rate"] == 0.75


def test_m5_two_external_files_with_same_basename_do_not_collide_in_manifest(
    tmp_path: Path,
) -> None:
    """M5: два зовнішні файли input.jsonl у різних теках отримують окремі ролі й обидва SHA-256."""
    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    dir_a.mkdir()
    dir_b.mkdir()

    ext_test = dir_a / "input.jsonl"
    ext_test.write_text(
        '{"id":"EX-01","split":"test","name":"Молоко коров’яче","expected_category_id":1,"expected_status":"suggested"}\n',
        encoding="utf-8",
    )
    ext_amb = dir_b / "input.jsonl"
    ext_amb.write_text(
        '{"id":"EA-01","split":"ambiguous","name":"Крем","expected_category_id":null,"expected_status":"needs_clarification"}\n',
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"

    run_evaluation(
        test_path=ext_test,
        ambiguous_path=ext_amb,
        output_dir=out_dir,
        timing_runs=1,
        validate_standard_sizes=False,
    )

    raw_cfg = (out_dir / "experiment-config.json").read_text(encoding="utf-8")
    assert str(tmp_path) not in raw_cfg
    cfg = json.loads(raw_cfg)

    expected_test_hash = sha256_file(ext_test)
    expected_amb_hash = sha256_file(ext_amb)
    assert expected_test_hash != expected_amb_hash

    assert cfg["input_datasets_sha256"]["test"]["sha256"] == expected_test_hash
    assert cfg["input_datasets_sha256"]["ambiguous"]["sha256"] == expected_amb_hash
    assert cfg["input_datasets_sha256"]["development"]["sha256"]
    assert cfg["input_datasets_sha256"]["category_cards"]["sha256"]
    assert cfg["frozen_component_sha256"]["<external:test>/input.jsonl"] == expected_test_hash
    assert cfg["frozen_component_sha256"]["<external:ambiguous>/input.jsonl"] == expected_amb_hash


@pytest.mark.parametrize("bad_timing_runs", [0, -1, -5, False])
def test_timing_runs_rejects_non_positive_programmatically_and_via_cli(
    tmp_path: Path,
    bad_timing_runs: int,
) -> None:
    """Додатковий дефект: timing_runs < 1 відхиляється до обчислень і запису файлів."""
    mini_test = tmp_path / "t.jsonl"
    mini_test.write_text(
        '{"id":"MT-01","split":"test","name":"Молоко коров’яче","expected_category_id":1,"expected_status":"suggested"}\n',
        encoding="utf-8",
    )
    mini_amb = tmp_path / "a.jsonl"
    mini_amb.write_text(
        '{"id":"MA-01","split":"ambiguous","name":"Крем","expected_category_id":null,"expected_status":"needs_clarification"}\n',
        encoding="utf-8",
    )
    out_dir = tmp_path / "should_not_exist"

    with pytest.raises(ValueError, match="timing_runs"):
        run_evaluation(
            test_path=mini_test,
            ambiguous_path=mini_amb,
            output_dir=out_dir,
            timing_runs=bad_timing_runs,
            validate_standard_sizes=False,
        )
    assert not out_dir.exists()

    if type(bad_timing_runs) is int:
        with pytest.raises(SystemExit) as exc_info:
            evaluate_main(
                [
                    "--test-path",
                    str(mini_test),
                    "--ambiguous-path",
                    str(mini_amb),
                    "--output-dir",
                    str(out_dir),
                    "--timing-runs",
                    str(bad_timing_runs),
                ]
            )
        assert exc_info.value.code != 0
        assert not out_dir.exists()
