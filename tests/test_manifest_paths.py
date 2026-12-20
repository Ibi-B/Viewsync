import json
from urllib.parse import urljoin
import pytest
from src.publish import publish_release
from tests.test_publish import _detail_path, make_release


def test_stable_manifest_and_all_links(tmp_path):
    path = publish_release(make_release(), tmp_path)
    assert path == tmp_path / 'v1/manifest.json'
    manifest = json.loads(path.read_text())
    root = tmp_path / 'v1'
    assert json.loads((root / manifest['manifest_path']).read_text()) == manifest
    assert manifest['path_base'] == 'v1-root'
    for entry in manifest['rows']:
        assert '\\' not in entry['path']
        assert not entry['path'].startswith('/')
        base = 'https://example.test/Viewsync/v1/'
        assert urljoin(base, entry['path']).startswith(base + 'releases/')
        row = json.loads((root / entry['path']).read_text())
        assert row['release_id'] == manifest['release_id']
        for item in row['items']:
            detail = json.loads((root / item['details_path']).read_text())
            assert detail['id'] == item['id']
    for key in (
        'people_path_template',
        'companies_path_template',
        'networks_path_template',
    ):
        if key in manifest:
            assert '\\' not in manifest[key]
            assert not manifest[key].startswith('/')
            assert manifest[key].startswith(f"releases/{manifest['release_id']}/")


def test_release_dates_survive_detail_publication(tmp_path):
    release = make_release()
    item = release['rows'][0]['items'][0]
    old_path = item['details_path']
    detail_document = release['item_details'].pop(old_path)
    detail_document['release_date'] = '2099-01-01'
    new_path = _detail_path(detail_document)
    item['details_path'] = new_path
    release['item_details'][new_path] = detail_document
    path = publish_release(release, tmp_path)
    root = path.parent
    manifest = json.loads(path.read_text())
    row = json.loads((root / manifest['rows'][0]['path']).read_text())
    detail = json.loads((root / row['items'][0]['details_path']).read_text())
    assert detail['release_date'] == '2099-01-01'


def test_rejects_unsafe_release_path(tmp_path):
    release = make_release()
    release['release_id'] = '../escape'
    with pytest.raises(ValueError):
        publish_release(release, tmp_path)
    assert not (tmp_path / 'v1/manifest.json').exists()
