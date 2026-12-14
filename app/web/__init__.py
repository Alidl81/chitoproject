from fastapi import APIRouter

from app.web.admin import router as admin_router
from app.web.auth import router as auth_router
from app.web.checkout import router as checkout_router
from app.web.customer import router as customer_router
from app.web.site import router as site_router

router = APIRouter()
router.include_router(auth_router)
router.include_router(admin_router)
router.include_router(checkout_router)
router.include_router(customer_router)
router.include_router(site_router)
