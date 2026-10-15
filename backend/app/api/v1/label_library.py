"""Member-visible, read-only browsing of the installed label_package/v1."""
from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import require_role
from app.schemas.common import ok
from app.services import label_library


router = APIRouter(prefix='/label-library', tags=['label-library'],
                   dependencies=[Depends(require_role('member'))])

NOT_CONFIGURED = '药品说明书库尚未配置，请联系管理员。'
LOAD_FAILED = '药品说明书库暂时加载不了，请联系管理员检查数据包。'


@router.get('/package')
def package_info():
    unavailable = dict(available=False, package_version=None, data_license=None,
                       source_label=None, label_count=0)
    try:
        package = label_library.load()
        if package is None:
            return ok(dict(unavailable, reason=NOT_CONFIGURED, reason_code='not_configured'))
        return ok(package.package_info())
    except Exception:
        # Never expose filesystem paths or exception text from an installed package.
        return ok(dict(unavailable, reason=LOAD_FAILED, reason_code='load_failed'))


def _package():
    try:
        package = label_library.load()
    except Exception:
        raise HTTPException(503, LOAD_FAILED) from None
    if package is None:
        raise HTTPException(503, NOT_CONFIGURED)
    return package


@router.get('/labels')
def list_labels(q: str = Query('', max_length=200), limit: int = Query(20, ge=1, le=100),
                offset: int = Query(0, ge=0, le=1000000)):
    package = _package()
    try:
        return ok(package.browse_labels(q, limit, offset))
    except Exception:
        raise HTTPException(503, LOAD_FAILED) from None


@router.get('/labels/{label_id}')
def get_label(label_id: str):
    package = _package()
    try:
        detail = package.browse_detail(label_id)
    except Exception:
        raise HTTPException(503, LOAD_FAILED) from None
    if detail is None:
        raise HTTPException(404, '没有找到这份说明书，请重新搜索。')
    return ok(detail)
