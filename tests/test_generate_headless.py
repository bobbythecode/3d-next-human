import pytest

from service.bootstrap import qt_imported
from service.session import generate


@pytest.mark.integration
def test_generate_obj_metres_without_qt():
    result = generate({"gender": 0.5, "age": 0.5, "height": 0.5, "weight": 0.5, "muscle": 0.5})
    assert result["unit"] == "m"
    assert result["up"] == "y"
    assert result["height_cm"] > 100
    assert result["height_cm"] < 220
    assert "\nv " in result["obj"] or result["obj"].startswith("v ") or "v " in result["obj"]
    faces = [line for line in result["obj"].splitlines() if line.startswith("f ")]
    verts = [line for line in result["obj"].splitlines() if line.startswith("v ")]
    assert len(verts) > 1000
    assert len(faces) > 1000
    sample = verts[100].split()
    y = float(sample[2])
    assert y < 3.0
    ys = [float(line.split()[2]) for line in verts]
    assert min(ys) == pytest.approx(0.0, abs=0.02)
    assert max(ys) == pytest.approx(result["height_cm"] / 100.0, abs=0.08)
    assert result["applied"]["gender"] == 0.5
    assert qt_imported() is False


@pytest.mark.integration
def test_generate_applies_height_cm_and_gender():
    short = generate({"height_cm": 150, "gender": 0.0, "age": 0.5, "weight": 0.5, "muscle": 0.5})
    tall = generate({"height_cm": 180, "gender": 1.0, "age": 0.5, "weight": 0.5, "muscle": 0.5})
    assert short["applied"]["height_cm"] == 150.0
    assert short["applied"]["gender"] == 0.0
    assert tall["applied"]["height_cm"] == 180.0
    assert tall["applied"]["gender"] == 1.0
    assert abs(short["height_cm"] - 150.0) < 8.0
    assert abs(tall["height_cm"] - 180.0) < 8.0
    assert tall["height_cm"] > short["height_cm"] + 15.0
    assert qt_imported() is False


@pytest.mark.integration
def test_generate_rejects_unknown_modifier():
    from service.modifier_request import ModifierRequestError

    with pytest.raises(ModifierRequestError, match="unknown modifier"):
        generate({"modifiers": {"not-a-real-slider": 0.5}})


@pytest.mark.integration
def test_generate_applies_head_and_torso_modifiers():
    baseline = generate({"gender": 0.5, "age": 0.5, "weight": 0.5, "muscle": 0.5, "height": 0.5})
    shaped = generate(
        {
            "gender": 0.5,
            "age": 0.5,
            "weight": 0.5,
            "muscle": 0.5,
            "height": 0.5,
            "modifiers": {
                "eyes/r-eye-scale-decr|incr": 0.8,
                "torso/torso-scale-horiz-decr|incr": 0.7,
            },
        }
    )
    assert shaped["obj"] != baseline["obj"]
    assert qt_imported() is False


@pytest.mark.integration
def test_generate_applies_tpose_differently_from_rest():
    rest = generate({"pose": {"id": "rest"}})
    tpose = generate({"pose": {"id": "tpose"}})
    assert rest["pose"]["id"] == "rest"
    assert tpose["pose"]["id"] == "tpose"
    assert tpose["obj"] != rest["obj"]


@pytest.mark.integration
def test_generate_applies_body_cm_bust_differently():
    narrow = generate(
        {
            "height_cm": 165,
            "gender": 0.0,
            "body": {"bust": 82, "waist": 64, "hips": 88},
        }
    )
    wide = generate(
        {
            "height_cm": 165,
            "gender": 0.0,
            "body": {"bust": 98, "waist": 78, "hips": 104},
        }
    )
    assert narrow["applied"]["body"]["bust"] == 82.0
    assert wide["applied"]["body"]["bust"] == 98.0
    assert narrow["obj"] != wide["obj"]
    assert qt_imported() is False


@pytest.mark.integration
def test_failed_generate_does_not_poison_the_next_request():
    """A request that dies mid-apply must not leave a stale shape signature behind."""
    from unittest import mock

    from service import session
    from service.pose_catalog import pose_units_map

    unit = next(k for k, group in pose_units_map().items() if group == "body")
    shape_a = {"height_cm": 170, "gender": 0.2, "pose_units": {unit: 0.5}}
    reference = session.generate(shape_a)["obj"]
    session._GENERATE_CACHE.clear()  # force a recompute for A, shape signature stays A

    shape_b = {"height_cm": 190, "gender": 1.0, "body": {"waist": 60}}
    with mock.patch.object(session, "apply_body_cm", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError):
            session.generate(shape_b)

    same = session.generate(shape_a)["obj"] == reference
    # assert on the bool: pytest would otherwise difflib two huge OBJ strings
    assert same, "request after a failed generate was served from a half-applied body"


@pytest.mark.integration
def test_same_measures_give_one_body_whatever_their_order():
    """The default All Mean and the one saved in a design file send the same numbers in another order."""
    from service import session
    from service.body_measures import BODY_KEY_TO_MEASURE, measure_cm

    body = {"bust": 99.8407, "hips": 103.478, "waist": 84.3338, "wrist": 16.5945, "neck_w": 18.9328, "underbust": 86.2455, "shoulder_w": 36.4568}
    objs = []
    for keys in (list(body), sorted(body)):
        session._GENERATE_CACHE.clear()
        session._SHAPE_SIG = None
        objs.append(generate({"height_cm": 171.99, "gender": 0.5, "body": {key: body[key] for key in keys}})["obj"])
        for key in ("bust", "waist", "hips", "underbust"):
            assert abs(measure_cm(session._HUMAN, BODY_KEY_TO_MEASURE[key]) - body[key]) < 1.0, key
    same = objs[0] == objs[1]
    assert same, "the order of the body keys changed the mannequin"


@pytest.mark.integration
def test_linked_measures_are_fitted_again_when_they_push_each_other_off():
    from service import session
    from service.body_measures import BODY_KEY_TO_MEASURE, measure_cm

    body = {"bust": 82, "waist": 64, "hips": 88, "underbust": 72}
    generate({"height_cm": 165, "gender": 0.0, "body": body})
    # one round left the bust 8.6 cm over
    assert abs(measure_cm(session._HUMAN, BODY_KEY_TO_MEASURE["bust"]) - 82) < 4
