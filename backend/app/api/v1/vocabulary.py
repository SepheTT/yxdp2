from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile, File
from psycopg.errors import UniqueViolation
from app.api.deps import get_current_user, get_db
from app.schemas.common import ok
from app.schemas.vocabulary import HospitalRequest, HospitalEditRequest, DraftRequest, BatchRequest, PublishRequest, ImportConfirmRequest
from app.services import vocabulary_io
from app.services import vocabulary_admin as service, terminology_store as store

router = APIRouter(prefix='/vocabulary', tags=['vocabulary'])

def invoke(fn, *args, **kwargs):
    try:
        return ok(fn(*args, **kwargs))
    except UniqueViolation:
        raise HTTPException(409, '该医院名称已登记，请选择已有医院。') from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None

def no_cache(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'

@router.get('/scopes')
def scopes(response: Response, conn=Depends(get_db), user=Depends(get_current_user)):
    no_cache(response)
    return invoke(lambda: {'items': service.scopes(conn, user.user_id)})

@router.post('/scopes')
def create(request: HospitalRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    service.reviewer(conn, user.user_id, admin=True)
    return invoke(store.create_hospital_scope, conn, hospital_name=request.hospital_name,
                  approval_basis=request.approval_basis, user_id=user.user_id)

@router.patch('/scopes/{scope_id}/hospital')
def rename(scope_id: str, request: HospitalEditRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    return invoke(service.rename, conn, scope_id, request, user.user_id)

@router.get('/scopes/{scope_id}')
def detail(scope_id: str, response: Response, conn=Depends(get_db), user=Depends(get_current_user)):
    no_cache(response)
    return invoke(service.detail, conn, scope_id, user.user_id)

@router.put('/scopes/{scope_id}/draft')
def draft(scope_id: str, request: DraftRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    return invoke(service.save, conn, scope_id, request.revision, request.draft, user.user_id)

@router.get('/candidates')
def candidates(response: Response, scope_id: str | None = None, status: str = Query('pending', pattern='^(pending|draft|published|rejected|all)$'),
               offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), conn=Depends(get_db), user=Depends(get_current_user)):
    no_cache(response)
    return invoke(service.candidates, conn, user.user_id, scope_id=scope_id, status=status, offset=offset, limit=limit)

@router.post('/candidates/batch')
def batch(request: BatchRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    if request.action == 'confirm' and not (request.scope_id and request.scope_revision and request.concept_id):
        raise HTTPException(400, '请选择来源医院和对应含义。')
    return invoke(service.batch, conn, request, user.user_id)

@router.post('/scopes/{scope_id}/publish')
def publish(scope_id: str, request: PublishRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    return invoke(service.publish, conn, scope_id, request.revision, request.draft_hash, user.user_id)

@router.get('/scopes/{scope_id}/export')
def export_scope(scope_id: str, format: str = Query('xlsx', pattern='^(xlsx|csv)$'), template: bool = False, conn=Depends(get_db), user=Depends(get_current_user)):
    try:
        data = vocabulary_io.export(conn, scope_id, user.user_id, format, template=template)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(data, media_type='text/csv; charset=utf-8' if format == 'csv' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Cache-Control': 'private, no-store', 'Content-Disposition': f'attachment; filename="vocabulary.{format}"'})

@router.post('/scopes/{scope_id}/import/preview')
async def preview_import(scope_id: str, response: Response, file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
    service.reviewer(conn, user.user_id)
    no_cache(response)
    try:
        content = await file.read(vocabulary_io.MAX_BYTES + 1)
        rows = vocabulary_io.parse_file(file.filename or '', content)
        return invoke(vocabulary_io.preview, conn, scope_id, rows, user.user_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    finally:
        await file.close()

@router.post('/scopes/{scope_id}/import/confirm')
def confirm_import(scope_id: str, request: ImportConfirmRequest, response: Response, conn=Depends(get_db), user=Depends(get_current_user)):
    no_cache(response)
    return invoke(vocabulary_io.confirm, conn, scope_id, request, user.user_id)
