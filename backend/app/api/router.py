from fastapi import APIRouter

from app.api.v1.admin import router as admin_router
from app.api.v1.admin_governance import router as admin_governance_router
from app.api.v1.admin_formal_gates import router as admin_formal_gates_router
from app.api.v1.admin_knowledge import router as admin_knowledge_router
from app.api.v1.agents import router as agents_router
from app.api.v1.assessments import router as assessments_router
from app.api.v1.auth import router as auth_router
from app.api.v1.content_blocks import router as content_blocks_router
from app.api.v1.courses import router as courses_router
from app.api.v1.exports import router as exports_router
from app.api.v1.generation import router as generation_router
from app.api.v1.goals import router as goals_router
from app.api.v1.health import router as health_router
from app.api.v1.internal_formal_v2 import router as internal_formal_v2_router
from app.api.v1.learning import router as learning_router
from app.api.v1.learning_overview import router as learning_overview_router
from app.api.v1.multi_agent import router as multi_agent_router
from app.api.v1.my import router as my_router
from app.api.v1.profile import router as profile_router
from app.api.v1.profiles import router as profiles_router
from app.api.v1.quality import router as quality_router
from app.api.v1.scenes import router as scenes_router
from app.api.v1.slide_thumbnails import router as slide_thumbnails_router
from app.api.v1.stage14c import router as stage14c_router
from app.api.v1.tutor import router as tutor_router
from app.api.v1.tts import router as tts_router
from app.core.config import get_settings

settings = get_settings()

api_router = APIRouter(prefix=settings.api_v1_prefix)
api_router.include_router(admin_router)
api_router.include_router(admin_governance_router)
api_router.include_router(admin_formal_gates_router)
api_router.include_router(admin_knowledge_router)
api_router.include_router(agents_router)
api_router.include_router(assessments_router)
api_router.include_router(auth_router)
api_router.include_router(content_blocks_router)
api_router.include_router(courses_router)
api_router.include_router(exports_router)
api_router.include_router(generation_router)
api_router.include_router(goals_router)
api_router.include_router(health_router)
api_router.include_router(internal_formal_v2_router)
api_router.include_router(learning_router)
api_router.include_router(learning_overview_router)
api_router.include_router(multi_agent_router)
api_router.include_router(my_router)
api_router.include_router(profile_router)
api_router.include_router(profiles_router)
api_router.include_router(quality_router)
api_router.include_router(scenes_router)
api_router.include_router(slide_thumbnails_router)
api_router.include_router(stage14c_router)
api_router.include_router(tts_router)
api_router.include_router(tutor_router)
