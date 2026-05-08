"""
图片生成服务模块
使用火山方舟 Seedream API 生成小红书风格配图
"""
import os
import asyncio
import base64
import uuid
import random
import httpx
from pathlib import Path
from typing import List, Optional
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()


class ImageService:
    """图片生成服务类"""

    XHS_STYLE_PROMPT = """请根据以下 brief 生成一张小红书竖版商业海报：

【海报 brief】
{content}

【硬性要求】
- 比例：3:4 竖版构图（适合手机浏览）
- 类型：知识付费/训练营/项目总结类小红书商业海报
- 画面结构：大标题区、强调色块、模块列表卡片、勾选卖点栏、手绘圈线或下划线标注
- 信息必须围绕 brief，不要新增 brief 之外的课程名、项目名、价格、承诺、背书
- 字体风格：粗体大标题，层级清晰，排版整齐，强对比
- 色彩：参考 brief 的配色，背景干净，重点色突出
- 可以出现中文海报文字，但必须尽量清晰、短句、少字，不要生成乱码

请生成一张像真实小红书封面图的高转化海报。"""

    FALLBACK_PROMPTS = [
        "小红书竖版知识付费海报，大标题区，模块列表卡片，勾选卖点栏，蓝白强对比配色，手绘下划线标注，3:4竖版构图",
        "小红书竖版训练营招生海报，粗体标题，黄色强调色块，三段式清单，手绘圈注，黑黄高对比配色，3:4竖版构图",
        "小红书竖版项目复盘海报，大标题，重点词放大，模块卡片，底部勾选栏，绿白清爽配色，3:4竖版构图",
    ]

    def __init__(self):
        self.api_key = os.getenv("ARK_API_KEY", "")
        self.base_url = os.getenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")
        self.model = os.getenv("IMAGE_MODEL", "doubao-seedream-5-0-260128")
        
        self.image_dir = Path("static/images/generated")
        self.image_dir.mkdir(parents=True, exist_ok=True)

        if not self.api_key:
            raise ValueError("ARK_API_KEY 未配置")

    def _build_api_url(self) -> str:
        return f"{self.base_url}/images/generations"

    def _save_image(self, image_base64: str, prefix: str = "xhs") -> str:
        """保存 base64 图片到本地"""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        unique_id = str(uuid.uuid4())[:8]
        filename = f"{prefix}_{timestamp}_{unique_id}.png"
        
        file_path = self.image_dir / filename
        with open(file_path, "wb") as f:
            f.write(base64.b64decode(image_base64))
        
        return f"/static/images/generated/{filename}"

    async def _call_seedream_api(self, prompt: str) -> Optional[str]:
        """调用火山方舟 Seedream 图片生成 API"""
        url = self._build_api_url()
        
        payload = {
            "model": self.model,
            "prompt": prompt,
            "size": "2k",
            "response_format": "b64_json",
            "watermark": False,
        }
        
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}"
        }
        
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                result = response.json()
                
                if "data" in result and result["data"]:
                    first_image = result["data"][0]
                    if "b64_json" in first_image:
                        return first_image["b64_json"]
                
                print(f"[ImageService] API 响应中未找到图片数据")
                return None
                
        except httpx.HTTPStatusError as e:
            print(f"[ImageService] HTTP 错误: {e.response.status_code}, {e.response.text[:500]}")
            return None
        except Exception as e:
            print(f"[ImageService] 请求异常: {e}")
            return None

    async def generate_single_image(
        self,
        prompt: str,
        optimize_for_xhs: bool = True,
    ) -> Optional[str]:
        """生成单张图片（失败时使用备用提示词重试一次）"""
        current_prompt = self.XHS_STYLE_PROMPT.format(content=prompt) if optimize_for_xhs else prompt
        
        print(f"[ImageService] 生成图片: {prompt[:50]}...")
        
        # 首次尝试
        image_base64 = await self._call_seedream_api(current_prompt)
        if image_base64:
            image_path = self._save_image(image_base64)
            print(f"[ImageService] 图片生成成功: {image_path}")
            return image_path
        
        # 使用备用提示词重试
        print(f"[ImageService] 首次失败，使用备用提示词重试...")
        await asyncio.sleep(1)
        
        fallback_prompt = random.choice(self.FALLBACK_PROMPTS)
        image_base64 = await self._call_seedream_api(fallback_prompt)
        if image_base64:
            image_path = self._save_image(image_base64)
            print(f"[ImageService] 备用提示词成功: {image_path}")
            return image_path
        
        print(f"[ImageService] 图片生成失败，跳过")
        return None

    async def generate_images(
        self,
        visual_points: List[str],
        optimize_for_xhs: bool = True,
    ) -> List[str]:
        """批量生成配图（并行）"""
        if not visual_points:
            return []

        tasks = [
            self.generate_single_image(prompt=point, optimize_for_xhs=optimize_for_xhs)
            for point in visual_points
        ]
        results = await asyncio.gather(*tasks)

        image_paths = [path for path in results if path is not None]
        print(f"[ImageService] 成功生成 {len(image_paths)}/{len(visual_points)} 张图片")
        return image_paths


# 单例实例
image_service = ImageService()
