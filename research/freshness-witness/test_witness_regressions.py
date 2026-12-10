"""Adversarial regression tests for the disposable freshness-witness prototype.

These encode the behaviour observed in the recorded experiment matrix (fw-experiments-run3.json) so that a
change to the prototype which silently weakens a refusal, or silently loses an availability property, fails here.
They are exploratory research tests: they qualify nothing, and they run only against the public facade.

Run (from this directory, with the frozen v6 package importable or FW_RUNTIME_ROOT pointing at a clean checkout):
    FW_RUNTIME_ROOT=/path/to/v6 python -B -m pytest -q test_witness_regressions.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import experiments as X
from witness_prototype import (
    SQLiteWitness,
    observe_commitment,
)

RUNTIME_ROOT = os.environ.get("FW_RUNTIME_ROOT")
WITNESSED = ("in_store", "out_file", "out_sqlite")
OUTSIDE = ("out_file", "out_sqlite")


@pytest.fixture(scope="session", autouse=True)
def _runtime():
    X.load_runtime(Path(RUNTIME_ROOT) if RUNTIME_ROOT else None)


@pytest.fixture
def root(tmp_path):
    return tmp_path


# --- baseline and the two headline attacks -----------------------------------------------------------------

@pytest.mark.parametrize("mode", X.MODES)
def test_clean_restart_is_fresh_and_serves_everything(mode, root):
    r = X.s0_clean_restart(mode, root)
    assert r["outcome"] == "fresh" and r["alpha_visible"] and r["beta_visible"]


@pytest.mark.parametrize("mode", ("none", "in_store"))
def test_state_local_and_in_store_witness_serve_rolled_back_state(mode, root):
    """Negative control: anything that lives inside the attacked state cannot see a whole-store rollback."""
    r = X.s1_snapshot_rollback(mode, root)
    assert r["classification"] == "stale_state_served" and r["late_record_visible"] is False


@pytest.mark.parametrize("mode", OUTSIDE)
def test_outside_witness_refuses_rollback(mode, root):
    r = X.s1_snapshot_rollback(mode, root)
    assert r["outcome"] == "refused" and r["code"] == "rollback_detected"


@pytest.mark.parametrize("mode", ("none", "in_store"))
@pytest.mark.parametrize("permanent", (False, True))
def test_erasure_resurrects_without_outside_witness(mode, permanent, root):
    r = X._erasure_resurrection(mode, root, permanent)
    assert r["classification"] == "resurrected"


@pytest.mark.parametrize("mode", OUTSIDE)
@pytest.mark.parametrize("permanent", (False, True))
def test_outside_witness_refuses_resurrection(mode, permanent, root):
    r = X._erasure_resurrection(mode, root, permanent)
    assert r["classification"] == "resurrection_refused" and r["code"] == "rollback_detected"


# --- availability: the witness must not become a denial-of-service lever -------------------------------------

@pytest.mark.parametrize("mode", WITNESSED)
def test_missing_witness_fail_closed_refuses_but_degraded_mode_serves_flagged_reads(mode, root):
    r = X.s3_missing_witness(mode, root)
    assert r["fail_closed"]["outcome"] == "refused" and r["fail_closed"]["code"] == "witness_unavailable"
    d = r["degraded_read_only"]
    assert d["outcome"] == "degraded_read_only"
    assert d["alpha_visible"] and d["beta_visible"], "unrelated memory must stay readable"
    assert d["recall_flagged"] == {"verified": False, "reason": "witness_unavailable"}
    assert d["write"] == "refused:degraded_read_only"


@pytest.mark.parametrize("mode", WITNESSED)
def test_interrupted_witness_update_rolls_forward_within_tolerance(mode, root):
    r = X.s4_stale_witness_lag1(mode, root)
    assert r["outcome"] == "roll_forward" and r["alpha_visible"] and r["beta_visible"]


@pytest.mark.parametrize("mode", WITNESSED)
def test_witness_lag_beyond_tolerance_is_refused(mode, root):
    r = X.s4b_stale_witness_lag3(mode, root)
    assert r["outcome"] == "refused" and r["code"] == "witness_stale_beyond_tolerance"


@pytest.mark.parametrize("mode", WITNESSED)
def test_torn_witness_tail_recovers_but_whole_corruption_refuses(mode, root):
    assert X.s5_corrupt_witness_tail(mode, root)["outcome"] == "roll_forward"
    whole = X.s5b_corrupt_witness_whole(mode, root / "whole")
    assert whole["outcome"] == "refused" and whole["code"] == "witness_missing"


@pytest.mark.parametrize("mode", WITNESSED)
def test_store_ahead_by_one_after_interruption_rolls_forward(mode, root):
    r = X.s8_interruption_windows(mode, root)
    assert r["i_store_ahead_by_one"]["outcome"] == "roll_forward"


@pytest.mark.parametrize("mode", X.MODES)
def test_runtime_sidecar_split_is_refused_by_the_runtime_itself(mode, root):
    """The #821-shaped split (SQLite and configuration-binding.json disagree) is refused before the witness runs."""
    r = X.s8_interruption_windows(mode, root)
    for window in ("iii_sqlite_ahead_of_sidecar", "iv_sidecar_ahead_of_sqlite"):
        assert r[window]["outcome"] == "refused" and r[window]["code"] == "runtime_recovery_error"


# --- substitution ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", OUTSIDE)
def test_same_generation_conflicting_commitment_is_refused(mode, root):
    r = X.s6_same_generation_conflict(mode, root)
    assert r["outcome"] == "refused" and r["code"] == "same_generation_conflict"


@pytest.mark.parametrize("mode", OUTSIDE)
def test_identical_twin_substitution_is_a_known_limitation(mode, root):
    """Byte-identical twins carry identical commitments; the witness cannot distinguish them. Documented, not fixed."""
    r = X.s6b_identical_twin_substitution(mode, root)
    assert r["twin_sqlite_bytes_identical"] is True and r["outcome"] == "fresh"


@pytest.mark.parametrize("mode", X.MODES)
def test_cross_tenant_substitution_is_refused_by_the_runtime(mode, root):
    r = X.s7_cross_tenant_substitution(mode, root)
    assert r["outcome"] == "refused" and r["code"] == "runtime_recovery_error"


# --- authorized recovery -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", OUTSIDE)
def test_authorized_restore_opens_new_epoch_and_keeps_forgotten_memory_forgotten(mode, root):
    r = X.s10_authorized_recovery(mode, root)
    assert r["open_before_restore"]["code"] == "rollback_detected"
    assert r["self_authorized"] == "refused:self_authorized_restore_refused"
    assert r["wrong_generation"] == "refused:restore_authorization_mismatch"
    assert r["restore_receipt"]["reapplied_forgets"] == ["memory:alpha"] and r["epoch_after"] == 1
    assert r["forgotten_alpha_stays_forgotten"] and r["unrelated_beta_available"]
    assert r["re_rollback_after_restore"]["code"] == "rollback_detected"


def test_in_store_witness_restore_cannot_reapply_forgets(root):
    """The co-restored in-store witness has forgotten the erasure list: a structural limitation of that placement."""
    r = X.s10_authorized_recovery("in_store", root)
    assert r["restore_receipt"]["reapplied_forgets"] == [] and r["forgotten_alpha_stays_forgotten"] is False


# --- concurrency (slow-ish: spawns two processes) ------------------------------------------------------------

@pytest.mark.parametrize("mode", WITNESSED)
def test_concurrent_writers_leave_witness_equal_to_store(mode, root):
    r = X.s9b_concurrent_writers_long_lived(mode, root, Path(RUNTIME_ROOT) if RUNTIME_ROOT else None)
    assert r["witness_matches_store"] is True
    assert all(w["witness_refusal"] == {} for w in r["workers"]), "witness races must not surface as refusals"


@pytest.mark.parametrize("mode", WITNESSED)
def test_concurrent_reader_sees_no_witness_refusals(mode, root):
    r = X.s11_single_writer_concurrent_reader(mode, root, Path(RUNTIME_ROOT) if RUNTIME_ROOT else None)
    assert r["witness_matches_store"] is True
    assert r["reader"]["witness_refusal"] == {} and r["writer"]["witness_refusal"] == {}


# --- unit: the SQLite backend defect found in run 1 ----------------------------------------------------------

def test_sqlite_witness_append_skips_corrupt_rows(root):
    """Run 1 defect: append() parsed the latest row without validation and crashed on a corrupt tail row."""
    import sqlite3
    store = root / "store"; c = X.cfg("out_sqlite", root)
    ids = X.seed(store, c)
    db = root / "witness-outside" / "witness.sqlite3"
    conn = sqlite3.connect(db)
    store_id = conn.execute("SELECT DISTINCT store_id FROM witness").fetchone()[0]
    conn.execute("INSERT INTO witness(store_id, seq, epoch, generation, record_json, digest) "
                 "VALUES (?, (SELECT MAX(seq)+1 FROM witness WHERE store_id=?), 0, 0, ?, 'corrupt')",
                 (store_id, store_id, "{not json"))
    conn.commit(); conn.close()
    with X.wopen(store, c) as wm:  # open must still find the MAC-valid head below the corrupt row ...
        assert wm.open_report.outcome == "fresh"
        assert wm.remember("memory:gamma", "synthetic gamma")["committed"]  # ... and append must skip it, not crash
        commitment = observe_commitment(store)
        assert wm.head["generation"] == commitment.generation
    head, _ = SQLiteWitness(db).head(store_id)
    assert head["generation"] == commitment.generation
    with X.wopen(store, c) as wm:
        assert X.visible(wm, "memory:alpha", "synthetic alpha violet", ids["alpha"])
