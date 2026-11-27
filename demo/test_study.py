from pathlib import Path
import shutil
import pytest
from streamlit.testing.v1 import AppTest
from demo.study import study_summary,SUMMARY
from demo.artifacts import Unavailable

ROOT=Path(__file__).resolve().parents[1]

def test_saved_summary_and_separate_historical_view():
    rows=study_summary(ROOT)
    assert len(rows)==3 and all(r['Faulty runs detected']=='10/10' for r in rows)
    app=AppTest.from_file(str(ROOT/'demo/app.py'),default_timeout=30).run()
    assert not app.exception and not app.error
    assert any('Development-qualified' in item.value for item in app.success)
    assert len(app.get('vega_lite_chart'))==3
    assert app.radio(key='response_source').value=='Saved live smoke'


def test_missing_summary_is_explicit_and_sections_survive(monkeypatch):
    import demo.study
    monkeypatch.setattr(demo.study,'study_summary',lambda root:(_ for _ in ()).throw(Unavailable('Saved summary missing')))
    app=AppTest.from_file(str(ROOT/'demo/app.py'),default_timeout=30).run()
    assert not app.exception and any('Saved summary missing' in e.value for e in app.error)
    assert len(app.get('vega_lite_chart'))==3
    assert app.radio(key='response_source').value=='Saved live smoke'


def test_modified_summary_rejected(tmp_path):
    target=tmp_path/SUMMARY;target.parent.mkdir(parents=True)
    target.write_text('{}')
    (tmp_path/'demo').mkdir();shutil.copyfile(ROOT/'demo/study-index.json',tmp_path/'demo/study-index.json')
    with pytest.raises(Unavailable,match='fingerprint'):study_summary(tmp_path)
