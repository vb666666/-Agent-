"""
服务模块 - 提供 LLM 和图片生成服务
"""
from app.services.llm_service import llm_service, LLMUsageInfo, TopicsResponse, StreamResult
from app.services.llm_router import llm_router
from app.services.image_service import image_service
from app.services.trend_service import trend_service


def get_llm_service():
    """获取 LLM 服务实例"""
    return llm_service


def get_llm_router():
    """获取 LLM 路由器实例"""
    return llm_router


def get_image_service():
    """获取图片服务实例"""
    return image_service


def get_trend_service():
    """获取趋势采集服务实例"""
    return trend_service
