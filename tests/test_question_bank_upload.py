"""Question Bank upload: uploaded PDFs must be saved and listed in their folder."""
import io
from unittest.mock import patch

import pytest

from blueprints.class_management.models import QuestionBankFile, QuestionBankFolder
from extensions import db
from tests.conftest import login_client

PDF_BYTES = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


@pytest.fixture
def qb_upload_dir(tmp_path, monkeypatch):
    import blueprints.class_management.routes as routes
    monkeypatch.setattr(routes, 'QUESTION_BANK_UPLOAD_FOLDER', str(tmp_path))
    return tmp_path


def _make_folder(app, name='First Year/Contract'):
    with app.app_context():
        db.session.add(QuestionBankFolder(name=name))
        db.session.commit()
    return name


def _upload(client, folder, names):
    data = {
        'folder_name': folder,
        'question_year': '2025',
        'files': [(io.BytesIO(PDF_BYTES), n) for n in names],
    }
    return client.post(
        '/class-management/question-bank/upload',
        data=data,
        content_type='multipart/form-data',
    )


@patch('utils.ai.question_bank.extract_text_from_file', return_value='paper text')
def test_single_upload_is_saved(_mock_extract, app, client, teacher_user, windows, qb_upload_dir):
    folder = _make_folder(app)
    login_client(client, teacher_user['username'], window_id=windows['w1_id'])

    rv = _upload(client, folder, ['contract-2025.pdf'])
    assert rv.status_code == 302

    with app.app_context():
        rows = QuestionBankFile.query.filter_by(subject_name=folder).all()
        assert len(rows) == 1
        assert rows[0].title == 'contract-2025'


@patch('utils.ai.question_bank.extract_text_from_file', return_value='paper text')
def test_multiple_upload_saves_every_file(_mock_extract, app, client, teacher_user, windows, qb_upload_dir):
    folder = _make_folder(app)
    login_client(client, teacher_user['username'], window_id=windows['w1_id'])

    rv = _upload(client, folder, ['a.pdf', 'b.pdf', 'c.pdf'])
    assert rv.status_code == 302

    with app.app_context():
        titles = sorted(r.title for r in QuestionBankFile.query.filter_by(subject_name=folder).all())
        assert titles == ['a', 'b', 'c']


def test_per_file_ajax_upload_returns_json_and_prefixes_title(app, client, teacher_user, windows, qb_upload_dir):
    folder = _make_folder(app)
    login_client(client, teacher_user['username'], window_id=windows['w1_id'])

    for name in ['a.pdf', 'b.pdf']:
        rv = client.post(
            '/class-management/question-bank/upload',
            data={
                'folder_name': folder,
                'question_year': '2025',
                'title': 'Set A',
                'title_mode': 'prefix',
                'files': [(io.BytesIO(PDF_BYTES), name)],
            },
            content_type='multipart/form-data',
            headers={'X-Requested-With': 'XMLHttpRequest'},
        )
        assert rv.status_code == 200
        assert rv.get_json() == {'success': True, 'message': '1 PDF file(s) uploaded successfully.', 'uploaded': 1}

    with app.app_context():
        titles = sorted(r.title for r in QuestionBankFile.query.filter_by(subject_name=folder).all())
        assert titles == ['Set A - a', 'Set A - b']


def test_too_large_upload_reports_size_limit(app, client, teacher_user, windows, qb_upload_dir):
    folder = _make_folder(app)
    login_client(client, teacher_user['username'], window_id=windows['w1_id'])
    app.config['MAX_CONTENT_LENGTH'] = 1024
    try:
        rv = client.post(
            '/class-management/question-bank/upload',
            data={
                'folder_name': folder,
                'question_year': '2025',
                'files': [(io.BytesIO(PDF_BYTES * 100), 'big.pdf')],
            },
            content_type='multipart/form-data',
            headers={'X-Requested-With': 'XMLHttpRequest'},
        )
    finally:
        app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
    assert rv.status_code == 413
    assert rv.get_json()['success'] is False


@patch('utils.ai.question_bank.extract_text_from_file', side_effect=RuntimeError('ocr down'))
def test_upload_survives_extraction_failure(_mock_extract, app, client, teacher_user, windows, qb_upload_dir):
    folder = _make_folder(app)
    login_client(client, teacher_user['username'], window_id=windows['w1_id'])

    _upload(client, folder, ['a.pdf', 'b.pdf'])

    with app.app_context():
        assert QuestionBankFile.query.filter_by(subject_name=folder).count() == 2


def test_page_renders_upload_form_with_batch_script(app, client, teacher_user, windows):
    _make_folder(app)
    login_client(client, teacher_user['username'], window_id=windows['w1_id'])

    rv = client.get('/class-management/question-bank')
    assert rv.status_code == 200
    html = rv.get_data(as_text=True)
    assert 'data-qb-upload-form' in html
    assert "data.set('title_mode', 'prefix')" in html
