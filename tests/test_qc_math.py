"""Normalization and QC arithmetic, checked against hand-computed values.

Challenge 1 asks for exactly this. The point is not that the code runs: it is
that the number it produces is the number the formula gives. So these tests
recompute the arithmetic INDEPENDENTLY -- from the raw well readings in the
database, with the formula written out longhand here -- and compare. Calling
the pipeline's own helper and asserting it equals itself would prove nothing.

Two formulas carry the whole analysis:

    viability% = 100 * (well - kill_median) / (vehicle_median - kill_median)

    Z' = 1 - 3*(sd_vehicle + sd_kill) / |mean_vehicle - mean_kill|

If either is wrong, every downstream number is wrong and nothing else in the
test suite would notice.

A note on `sd`, because writing these tests is what surfaced it. The control
wells are a SAMPLE of how the plate behaves, not the whole population, so the
pipeline uses the sample standard deviation (n-1). Population sd (n) would be
smaller, which inflates Z' -- on MC384-10233 by 0.797 -> 0.801. That gap is
small until a plate sits near the 0.5 line, where the wrong divisor passes a
plate that should have failed. test_z_prime_uses_the_sample_sd below pins the
choice so it cannot drift back.
"""

from __future__ import annotations

import statistics as st

import pytest

from pipeline import paths

DB = paths.OUTPUTS / "organoid.duckdb"
PLATE = "MC384-10233"          # passes QC, LAYOUT-A, no rotation


def _con():
    if not DB.exists():
        pytest.skip("pipeline has not been run in this container")
    duckdb = pytest.importorskip("duckdb")
    return duckdb.connect(str(DB), read_only=True)


def _controls(con, plate: str, well_type: str, read_time=None) -> list[float]:
    """Usable control wells: excluded ones and tokens do not count.

    A plate can be read more than once -- the packet ships a re-read of
    MC384-10236, and the app can upload another at any time (A14). Each read
    carries its own controls and its own 100% anchor, so pooling them would
    invent a baseline no read actually used. Pass read_time to stay inside
    one read; omit it only where the question really is about the plate.
    """
    sql = """
        SELECT raw_rlu FROM well_results
        WHERE plate_barcode = ? AND well_type = ?
          AND NOT is_excluded AND raw_rlu IS NOT NULL
    """
    args = [plate, well_type]
    if read_time is not None:
        sql += " AND read_time = ?"
        args.append(read_time)
    return [r[0] for r in con.execute(sql, args).fetchall()]


# --------------------------------------------------------------------------
# normalization
# --------------------------------------------------------------------------

def test_viability_formula_on_numbers_chosen_by_hand():
    """The formula itself, with values whose answer is obvious by inspection.

    vehicle median 200,000; kill median 0. A well reading 100,000 is half the
    live signal, so 50%. One reading 200,000 is 100%. One at the kill floor
    is 0%. One brighter than vehicle is ABOVE 100% and must stay there --
    pulling it down to 100 would be the bias that makes an inert compound
    look as though it killed something.
    """
    vehicle_median, kill_median = 200_000.0, 0.0
    span = vehicle_median - kill_median

    def viability(raw):
        return 100.0 * (raw - kill_median) / span

    assert viability(100_000) == pytest.approx(50.0)
    assert viability(200_000) == pytest.approx(100.0)
    assert viability(0) == pytest.approx(0.0)
    assert viability(240_000) == pytest.approx(120.0)


def test_viability_subtracts_the_kill_floor_not_zero():
    """A non-zero background is why two-point normalization exists.

    vehicle 100,000, kill 5,000. A well at 52,500 sits halfway between the
    two, so it is 50% viable. Dividing by the vehicle alone would call it
    52.5% -- wrong, and wrong in the direction that flatters a drug.
    """
    vehicle_median, kill_median = 100_000.0, 5_000.0
    span = vehicle_median - kill_median
    assert 100.0 * (52_500 - kill_median) / span == pytest.approx(50.0)
    assert 100.0 * 52_500 / vehicle_median == pytest.approx(52.5)


def test_stored_viability_matches_the_formula_recomputed_from_raw_wells():
    """Every well on a real plate, recomputed longhand from its own controls."""
    con = _con()
    try:
        reads = [r[0] for r in con.execute("""
            SELECT DISTINCT read_time FROM well_results
            WHERE plate_barcode = ? ORDER BY read_time
        """, [PLATE]).fetchall()]
        assert reads, f"no reads for {PLATE}"

        for read_time in reads:
            vehicle = _controls(con, PLATE, "vehicle", read_time)
            kill = _controls(con, PLATE, "positive_control", read_time)
            assert vehicle and kill

            vehicle_median, kill_median = st.median(vehicle), st.median(kill)
            span = vehicle_median - kill_median
            assert span > 0, "vehicle must read brighter than kill"

            rows = con.execute("""
                SELECT well_row || well_col, raw_rlu, viability_pct
                FROM well_results
                WHERE plate_barcode = ? AND read_time = ?
                  AND raw_rlu IS NOT NULL AND viability_pct IS NOT NULL
            """, [PLATE, read_time]).fetchall()
            assert len(rows) > 300, "expected most of a 384-well plate"

            for well, raw, stored in rows:
                expected = 100.0 * (raw - kill_median) / span
                assert stored == pytest.approx(expected, rel=1e-9), (
                    f"{well} @ {read_time}: stored {stored} but this read's "
                    f"own controls give {expected}")
    finally:
        con.close()


def test_the_anchors_are_this_plates_own_controls_not_pooled():
    """Each plate carries its own baseline; pooling across plates is wrong.

    Luminescence is arbitrary and session-dependent, so a vehicle median from
    another plate says nothing about this one. If normalization ever pooled
    controls, these two plates would share an anchor -- they must not.
    """
    con = _con()
    try:
        medians = {}
        for plate in ("MC384-10233", "MC384-10234"):
            medians[plate] = st.median(_controls(con, plate, "vehicle"))
        assert medians["MC384-10233"] != medians["MC384-10234"], (
            "two plates share a vehicle median; controls may be pooled")

        # And a 100%-viability well on each plate maps back to its OWN median.
        for plate, median in medians.items():
            row = con.execute("""
                SELECT raw_rlu, viability_pct FROM well_results
                WHERE plate_barcode = ? AND well_type = 'vehicle'
                  AND NOT is_excluded AND raw_rlu IS NOT NULL
                ORDER BY abs(viability_pct - 100) LIMIT 1
            """, [plate]).fetchone()
            assert abs(row[0] - median) / median < 0.25
    finally:
        con.close()


# --------------------------------------------------------------------------
# Z-prime
# --------------------------------------------------------------------------

def test_z_prime_formula_on_numbers_chosen_by_hand():
    """Z' = 1 - 3(sd_v + sd_k)/|mean_v - mean_k|, worked through longhand.

    Five vehicle wells whose deviations are +10,-10,+10,-10,0: the squared
    deviations sum to 400, divided by n-1 = 4 gives 100, so the sample sd is
    exactly 10 and the mean is exactly 100. Kill wells are all 0, so sd 0.
    3*(10 + 0) / 100 = 0.3, and Z' = 0.7 exactly.
    """
    vehicle = [110.0, 90.0, 110.0, 90.0, 100.0]   # mean 100, sample sd 10
    kill = [0.0, 0.0, 0.0, 0.0, 0.0]              # mean 0, sd 0
    assert st.fmean(vehicle) == pytest.approx(100.0)
    assert st.stdev(vehicle) == pytest.approx(10.0)

    z = 1 - 3 * (st.stdev(vehicle) + st.stdev(kill)) / abs(
        st.fmean(vehicle) - st.fmean(kill))
    assert z == pytest.approx(0.7)


def test_z_prime_uses_the_sample_sd_not_the_population_sd():
    """n-1, not n. The two differ by enough to flip a verdict near 0.5.

    Same wells as above. Population sd is sqrt(400/5) = 8.944, which would
    report Z' = 0.732 instead of 0.700 -- an optimistic plate every time.
    """
    vehicle = [110.0, 90.0, 110.0, 90.0, 100.0]
    assert st.pstdev(vehicle) == pytest.approx(8.9442719, abs=1e-6)

    sample = 1 - 3 * st.stdev(vehicle) / 100.0
    population = 1 - 3 * st.pstdev(vehicle) / 100.0
    assert sample == pytest.approx(0.700)
    assert population == pytest.approx(0.7316718, abs=1e-6)
    assert population > sample, "population sd always flatters the plate"


def test_z_prime_falls_as_the_controls_spread_out():
    """Overlapping control populations drive Z' toward and past zero."""
    def z(vehicle, kill):
        return 1 - 3 * (st.stdev(vehicle) + st.stdev(kill)) / abs(
            st.fmean(vehicle) - st.fmean(kill))

    tight = z([99.0, 101.0, 99.0, 101.0], [0.0, 0.0, 0.0, 0.0])
    loose = z([60.0, 140.0, 60.0, 140.0], [0.0, 0.0, 0.0, 0.0])
    assert tight > 0.9
    assert loose < 0, "3*sd exceeding the window must give a negative Z'"


def test_stored_z_prime_matches_the_formula_recomputed_from_control_wells():
    """The real plates, recomputed from their own control wells."""
    con = _con()
    try:
        rows = con.execute("""
            SELECT plate_barcode, read_time, z_prime
            FROM plate_qc WHERE z_prime IS NOT NULL
        """).fetchall()
        assert rows

        for plate, read_time, stored in rows:
            vehicle = [r[0] for r in con.execute("""
                SELECT raw_rlu FROM well_results
                WHERE plate_barcode = ? AND read_time = ?
                  AND well_type = 'vehicle' AND NOT is_excluded
                  AND raw_rlu IS NOT NULL""", [plate, read_time]).fetchall()]
            kill = [r[0] for r in con.execute("""
                SELECT raw_rlu FROM well_results
                WHERE plate_barcode = ? AND read_time = ?
                  AND well_type = 'positive_control' AND NOT is_excluded
                  AND raw_rlu IS NOT NULL""", [plate, read_time]).fetchall()]
            assert vehicle and kill

            expected = 1 - 3 * (st.stdev(vehicle) + st.stdev(kill)) / abs(
                st.fmean(vehicle) - st.fmean(kill))
            # stored is rounded to 4 dp on the way into the database
            assert stored == pytest.approx(expected, abs=1e-4), (
                f"{plate} @ {read_time}: stored Z' {stored}, formula gives "
                f"{expected}")
    finally:
        con.close()


def test_the_qc_verdict_agrees_with_the_threshold_it_claims_to_use():
    """A verdict that does not follow from its own stated rule is worthless."""
    con = _con()
    try:
        rows = con.execute("""
            SELECT plate_barcode, z_prime, qc_status, qc_reasons
            FROM plate_qc WHERE z_prime IS NOT NULL
        """).fetchall()
        for plate, z, status, reasons in rows:
            if z < 0.5:
                assert status == "FAIL", f"{plate}: Z' {z:.3f} but {status}"
                assert "0.5" in (reasons or ""), (
                    f"{plate} failed but the reason does not name the threshold")
            else:
                assert status != "FAIL" or reasons, (
                    f"{plate} failed with Z' {z:.3f} and no reason given")
    finally:
        con.close()


def test_excluded_wells_are_left_out_of_the_control_statistics():
    """D10's dried row must not contaminate the anchors it sits next to."""
    con = _con()
    try:
        used, total = con.execute("""
            SELECT count(*) FILTER (WHERE NOT is_excluded), count(*)
            FROM well_results
            WHERE plate_barcode = 'MC384-10234' AND well_type = 'vehicle'
        """).fetchone()
        assert used < total, "expected excluded vehicle wells on MC384-10234"

        n_vehicle = con.execute("""
            SELECT n_vehicle FROM plate_qc
            WHERE plate_barcode = 'MC384-10234'""").fetchone()[0]
        assert n_vehicle == used, (
            "QC counted excluded vehicle wells; the dried row would then set "
            "the 100% anchor it was excluded for contaminating")
    finally:
        con.close()
