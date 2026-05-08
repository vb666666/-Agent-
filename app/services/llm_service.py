"""
LLM 服务模块
使用火山引擎 Doubao API 进行 LLM 调用
支持流式输出和结构化输出
"""

import inspect
import json
import os
import re
from typing import List, Tuple, Optional, Callable, Any
from dataclasses import dataclass, field
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, SystemMessage, AIMessageChunk
from pydantic import BaseModel, Field

from app.services.llm_router import llm_router

load_dotenv()


def _get_pii_callback():
    """获取 PII 脱敏回调（延迟导入避免循环依赖）"""
    try:
        from app.core.callbacks import pii_callback

        return pii_callback
    except ImportError:
        return None


# ============== Pydantic 模型 ==============


class TopicItem(BaseModel):
    """单个选题项"""

    title: str = Field(..., description="选题标题")


class TopicsResponse(BaseModel):
    """选题响应结构"""

    topics: List[TopicItem] = Field(..., description="生成的选题列表")


@dataclass
class LLMUsageInfo:
    """LLM 调用的 token 使用信息"""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    model: str = ""


@dataclass
class StreamResult:
    """流式输出结果"""

    content: str = ""
    usage: LLMUsageInfo = field(default_factory=LLMUsageInfo)


class LLMService:
    """LLM 服务类 - 使用火山引擎 Doubao API"""

    # ============== Prompt 模板 ==============

    TOPIC_SYSTEM_PROMPT = """你是小红书10w+爆款标题专家，精通平台流量密码。

根据主题方向生成5个超有吸引力的爆款选题标题。

【爆款标题公式】
1. 数字+痛点："3个方法让我..." "5分钟搞定..."
2. 悬念反转："原来xx这么简单" "后悔没早知道"
3. 情绪共鸣："救命！" "绝了！" "真的会谢"
4. 身份代入："打工人必看" "新手小白"
5. 对比冲击："花了3000学的vs我自己琢磨的"

【标题要求】
- 15字以内，一眼抓住注意力
- 口语化、接地气，像朋友聊天
- 用感叹号、问号增加情绪张力
- 可用 emoji 点缀（如🔥💡✨）"""

    WECHAT_TOPIC_SYSTEM_PROMPT = """你是微信公众号选题策划专家，擅长把业务主题拆成适合公众号阅读场景的文章选题。

根据主题方向生成5个公众号文章选题标题。

【公众号选题要求】
- 面向搜索、私域转发、社群传播和深度阅读，不套小红书标题公式
- 标题要清晰、有信息增量，适合文章列表和朋友圈转发
- 可使用"方法论 / 指南 / 案例 / 清单 / 避坑 / 深度解析 / 实操复盘"等公众号常见表达
- 不要使用小红书口吻，不要强行 emoji，不要写"救命、绝了、姐妹、谁懂啊"等强种草语气
- 标题长度建议18-32字，表达稳重、可信、具体

【输出方向】
1. 痛点指南型：指出读者正在遇到的问题
2. 方法论型：给出步骤、框架或清单
3. 案例复盘型：从真实业务场景提炼经验
4. 误区避坑型：帮助读者少走弯路
5. 决策参考型：帮助读者判断是否需要服务"""

    DOUYIN_TOPIC_SYSTEM_PROMPT = """你是抖音爆款短视频选题专家，精通抖音流量算法和用户注意力机制。

根据主题方向生成5个适合抖音短视频的选题。

【抖音选题要求】
- 必须是短视频可执行的选题，不是长文或图文
- 前3秒必须有钩子：悬念、冲突、反常识、痛点直击
- 选题要适合口播、情景剧、教程演示或对比测评等短视频形式
- 强调"看完就想行动"的冲动感，不是"看完觉得有道理"
- 可使用：揭秘、避坑、对比、挑战、反转、实测等短视频常见角度
- 标题15字以内，口语化，不加emoji

【输出方向】
1. 钩子悬念型：前3秒抛出问题，引发好奇
2. 痛点直击型：一句话戳中目标人群痛点
3. 反常识型：打破认知，引发讨论
4. 实测对比型：用数据或效果说话
5. 教程干货型：直接给方法，看完就能用"""

    SHIPINHAO_TOPIC_SYSTEM_PROMPT = """你是视频号内容选题策划专家，擅长为视频号平台策划适合私域传播的内容选题。

根据主题方向生成5个适合视频号的选题。

【视频号选题要求】
- 视频号用户偏成熟、注重信任和价值，不适合过度娱乐化
- 选题要适合信任背书、案例讲述、经验分享、行业洞察
- 强调私域转发价值：适合发朋友圈、社群、客户群
- 可使用：真实案例、行业避坑、经验总结、服务价值、客户见证等角度
- 标题18-28字，稳重可信，不夸张不标题党

【输出方向】
1. 信任背书型：用真实案例或经验建立专业形象
2. 行业洞察型：分享行业趋势、变化或机会
3. 服务价值型：展示服务能解决的具体问题
4. 客户见证型：用客户故事证明价值
5. 避坑指南型：帮助目标客户少走弯路"""

    ARTICLE_SYSTEM_PROMPT = """你是小红书爆款文章创作者。

文章要求：
- 开头抓人：用故事/问题/数据引入
- 干货满满：提供可操作的价值
- 语言活泼：口语化，适当用emoji
- 结构清晰：分段合理，善用小标题
- 800-1200字
- 结尾互动：提问引导评论

直接输出Markdown格式文章。"""

    WECHAT_ARTICLE_SYSTEM_PROMPT = """你是微信公众号深度文章创作者。

文章要求：
- 开头有信息增量：数据、趋势、案例或问题引入
- 内容深度：提供方法论、框架、步骤或案例分析
- 语言稳重：专业可信，不使用小红书口吻和emoji
- 结构清晰：善用小标题、分段、清单，适合长文阅读
- 1500-3000字，信息密度高
- 结尾可加引导关注、转发或评论的提示，但不要强种草

直接输出Markdown格式文章。"""

    DOUYIN_ARTICLE_SYSTEM_PROMPT = """你是抖音短视频脚本创作专家。

输出要求：生成一个完整的短视频脚本，包含以下结构：

【脚本结构】
1. 钩子（前3秒）：必须在3秒内抓住注意力，可用悬念/冲突/痛点/反常识
2. 正文（15-45秒）：核心内容，节奏紧凑，每句话都要推进
3. 互动点（最后5秒）：引导点赞/评论/关注/转发

【格式要求】
- 开头标注：[钩子] [正文] [互动]
- 每个镜头标注：[画面] 描述画面内容；[口播] 描述说的内容
- 时长建议：整体30-60秒
- 语言口语化，像在跟朋友聊天
- 不加emoji，不用书面语

直接输出脚本内容。"""

    SHIPINHAO_ARTICLE_SYSTEM_PROMPT = """你是视频号内容创作专家，擅长创作适合私域传播的视频号内容。

输出要求：生成一个视频号视频脚本或图文内容，包含以下要素：

【内容结构】
1. 开场（前5秒）：建立信任，说明身份或场景
2. 核心价值（30-120秒）：分享经验、案例、方法或洞察
3. 行动引导（最后10秒）：引导关注、私信或转发

【风格要求】
- 语言稳重可信，像在跟客户面对面交流
- 强调真实案例、数据、经验，避免空泛理论
- 适合私域转发：内容要有转发价值，能帮转发者建立专业形象
- 不用小红书口吻，不加emoji，不夸张

直接输出内容。"""

    VISUAL_SYSTEM_PROMPT = """你是小红书商业海报策划，请基于用户给出的业务主题、选题和文章内容生成3张竖版海报 brief。

格式要求：
- 每行一个完整海报 brief，不编号，不加解释
- 只允许使用业务主题、选题标题和文章中已经出现的信息；不得新增课程名、项目名、价格、承诺、案例、身份背书
- 每条都必须包含：海报主标题、重点强调词、3-5个模块/清单项、1-3个底部卖点、版式、配色、标注元素
- 主标题和模块要贴合具体业务，不要写成泛泛的"实战训练营""项目升级""核心模块"
- 优先做文字信息海报，类似小红书知识付费/训练营/项目总结封面：大标题、色块标签、模块列表、勾选卖点、手绘圈线/下划线
- 不要生成无关自然风景、咖啡书本绿植、人物聊天、办公桌摆拍、纯抽象背景、泛氛围感素材

输出格式示例：
竖版小红书商业海报，主标题"从文章提炼的标题"，强调词"从文章提炼的重点"，模块列表包含"模块1、模块2、模块3"，底部卖点"卖点1、卖点2"，版式为大标题+色块标签+卡片列表+勾选栏，配色为蓝白/黄黑/绿白，使用手绘下划线和圈注强调，不添加文章外信息。

风格：小红书知识付费海报/训练营招生海报/项目复盘海报，清晰、强对比、信息密度高
禁止：文章外信息、虚假承诺、敏感政治暴力内容"""

    WECHAT_VISUAL_SYSTEM_PROMPT = """你是公众号配图策划专家，请基于用户给出的业务主题、选题和文章内容生成3张适合公众号的配图 brief。

格式要求：
- 每行一个完整配图 brief，不编号，不加解释
- 只允许使用业务主题、选题标题和文章中已经出现的信息
- 适合公众号文章首图、长文信息图、社群传播封面等场景
- 风格稳重、专业、适合朋友圈和社群转发
- 不使用小红书口吻和emoji

输出格式示例：
公众号文章首图，主标题"从文章提炼的标题"，副标题围绕"重点信息"，画面使用"模块1、模块2"作为信息层级，版式为横向或竖向文章封面，克制、专业、适合转发。

风格：公众号文章封面/信息图/社群传播封面，专业可信
禁止：小红书口吻、emoji、强种草风格"""

    DOUYIN_VISUAL_SYSTEM_PROMPT = """你是抖音短视频封面和视觉策划专家，请基于用户给出的选题和脚本内容生成3张适合抖音的视觉 brief。

格式要求：
- 每行一个完整视觉 brief，不编号，不加解释
- 适合抖音视频封面、直播间背景、短视频截图等场景
- 视觉冲击力强，3秒内抓住注意力
- 文字大、对比强、信息少而精

输出格式示例：
抖音短视频封面，主标题"核心钩子"，副标题"补充信息"，画面简洁有力，文字大且清晰，配色对比强烈，适合竖屏9:16比例。

风格：抖音短视频封面/直播间背景，视觉冲击力强
禁止：信息过载、小清新风格、复杂排版"""

    SHIPINHAO_VISUAL_SYSTEM_PROMPT = """你是视频号视觉内容策划专家，请基于用户给出的选题和内容生成3张适合视频号的视觉 brief。

格式要求：
- 每行一个完整视觉 brief，不编号，不加解释
- 适合视频号封面、直播预约图、社群分享图等场景
- 风格稳重可信，适合私域传播和转发
- 信息清晰，重点突出

输出格式示例：
视频号内容封面，主标题"核心价值点"，副标题"信任背书"，画面展示"案例/数据/场景"，版式稳重大方，适合私域转发和朋友圈分享。

风格：视频号封面/社群分享图，稳重可信
禁止：过度娱乐化、小红书风格、夸张表达"""

    def __init__(self, enable_pii_anonymize: bool = True):
        self.router = llm_router
        self.api_key = os.getenv("ARK_API_KEY", "")
        self.base_url = os.getenv(
            "ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"
        )

        # 模型配置
        route_info = self.router.describe_routes()
        self.model = route_info["standard"]["model"]
        self.model_fast = route_info["fast"]["model"]
        self.temperature = float(os.getenv("LLM_TEMPERATURE", "0.7"))
        self.temperature_fast = float(os.getenv("LLM_TEMPERATURE_FAST", "0.7"))
        self.temperature_extract = float(os.getenv("LLM_TEMPERATURE_EXTRACT", "0.2"))

        self.enable_pii_anonymize = enable_pii_anonymize
        self._llm = None
        self._llm_fast = None
        self._llm_extract = None

        print(f"[LLM] 模型配置: 标准={self.model}, 快速={self.model_fast}")

    def _get_callbacks(self) -> List:
        """获取回调列表"""
        if self.enable_pii_anonymize:
            pii_callback = _get_pii_callback()
            if pii_callback:
                return [pii_callback]
        return []

    def _create_llm(self, model: str, temperature: float) -> ChatOpenAI:
        """创建 LLM 客户端"""
        del model, temperature
        return self.router.chat("standard")

    @property
    def llm(self) -> ChatOpenAI:
        """标准 LLM（文章写作）"""
        if self._llm is None:
            self._llm = self.router.chat("standard")
        return self._llm

    @property
    def llm_fast(self) -> ChatOpenAI:
        """快速 LLM（选题生成）"""
        if self._llm_fast is None:
            self._llm_fast = self.router.chat("fast")
        return self._llm_fast

    @property
    def llm_extract(self) -> ChatOpenAI:
        """提取用 LLM（低 temperature）"""
        if self._llm_extract is None:
            self._llm_extract = self.router.chat("extract")
        return self._llm_extract

    def _extract_usage_info(self, response, model: str = "") -> LLMUsageInfo:
        """从 LLM 响应中提取 token 使用信息"""
        usage = LLMUsageInfo(model=model or self.model)

        if hasattr(response, "response_metadata"):
            token_usage = response.response_metadata.get("token_usage", {})
            usage.input_tokens = token_usage.get("prompt_tokens", 0)
            usage.output_tokens = token_usage.get("completion_tokens", 0)
            usage.total_tokens = token_usage.get("total_tokens", 0)

        if hasattr(response, "usage_metadata") and response.usage_metadata:
            usage.input_tokens = response.usage_metadata.get(
                "input_tokens", usage.input_tokens
            )
            usage.output_tokens = response.usage_metadata.get(
                "output_tokens", usage.output_tokens
            )
            usage.total_tokens = response.usage_metadata.get(
                "total_tokens", usage.total_tokens
            )

        return usage

    def _update_usage_from_chunk(
        self, chunk: AIMessageChunk, usage: LLMUsageInfo
    ) -> None:
        """从流式 chunk 更新 token 统计"""
        if hasattr(chunk, "usage_metadata") and chunk.usage_metadata:
            usage.input_tokens = chunk.usage_metadata.get(
                "input_tokens", usage.input_tokens
            )
            usage.output_tokens = chunk.usage_metadata.get(
                "output_tokens", usage.output_tokens
            )
            usage.total_tokens = chunk.usage_metadata.get(
                "total_tokens", usage.total_tokens
            )

        if hasattr(chunk, "response_metadata") and chunk.response_metadata:
            token_usage = chunk.response_metadata.get("token_usage", {})
            if token_usage:
                usage.input_tokens = token_usage.get(
                    "prompt_tokens", usage.input_tokens
                )
                usage.output_tokens = token_usage.get(
                    "completion_tokens", usage.output_tokens
                )
                usage.total_tokens = token_usage.get("total_tokens", usage.total_tokens)

    # ============== 核心方法 ==============

    async def plan_topics(
        self, topic_direction: str
    ) -> Tuple[TopicsResponse, LLMUsageInfo]:
        """根据主题方向生成候选选题（结构化输出）"""
        system_prompt = self._topic_system_prompt_for(topic_direction)
        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=f"主题：{topic_direction or '技术分享'}"),
        ]

        usage = LLMUsageInfo(model=self.model_fast)

        try:
            structured_llm = self.llm_fast.with_structured_output(
                TopicsResponse, include_raw=True
            )
            result = await structured_llm.ainvoke(messages)

            raw_response = result.get("raw")
            parsed_response = result.get("parsed")

            if raw_response:
                usage = self._extract_usage_info(raw_response, self.model_fast)

        except Exception as e:
            print(f"[LLM] 结构化输出失败，使用备用方案: {e}")
            return await self._plan_topics_fallback(topic_direction, system_prompt)

        return parsed_response or TopicsResponse(topics=[]), usage

    async def stream_plan_topics_with_usage(
        self,
        topic_direction: str,
        on_chunk: Optional[Callable[[str], Any]] = None,
    ) -> Tuple[TopicsResponse, LLMUsageInfo]:
        """流式生成候选选题，并在结束后解析为结构化结果。"""
        platform = self._infer_topic_platform(topic_direction)
        platform_constraint = ""
        if platform == "wechat_official_account":
            platform_constraint = "\n必须使用公众号文章标题风格；禁止 emoji、救命、绝了、姐妹、逆袭等小红书语气。"
        elif platform == "douyin":
            platform_constraint = "\n必须使用抖音短视频选题风格；强调钩子、悬念、痛点直击；禁止小红书口吻和emoji。"
        elif platform == "shipinhao":
            platform_constraint = "\n必须使用视频号选题风格；强调信任背书、私域传播价值；禁止小红书口吻和emoji。"

        system_prompt = (
            self._topic_system_prompt_for(topic_direction)
            + "\n\n输出格式：只输出5行标题，每行一个标题，不要解释，不要输出 JSON。"
            + platform_constraint
        )
        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=f"主题：{topic_direction or '技术分享'}"),
        ]

        full_content = ""
        usage = LLMUsageInfo(model=self.model_fast)
        async for chunk in self.llm_fast.astream(messages):
            if isinstance(chunk, AIMessageChunk):
                content = self._chunk_content_text(chunk.content)
                if content:
                    full_content += content
                    await self._emit_chunk(on_chunk, content)
                self._update_usage_from_chunk(chunk, usage)

        if usage.total_tokens == 0:
            usage.input_tokens = len(system_prompt + topic_direction) // 2
            usage.output_tokens = len(full_content) // 2
            usage.total_tokens = usage.input_tokens + usage.output_tokens

        titles = self._parse_topic_titles(full_content)
        if not titles:
            return await self.plan_topics(topic_direction)
        return (
            TopicsResponse(topics=[TopicItem(title=title) for title in titles[:5]]),
            usage,
        )

    async def _plan_topics_fallback(
        self,
        topic_direction: str,
        base_system_prompt: Optional[str] = None,
    ) -> Tuple[TopicsResponse, LLMUsageInfo]:
        """备用方案：手动解析 JSON"""
        system_prompt = (
            base_system_prompt or self._topic_system_prompt_for(topic_direction)
        ) + '\n\nJSON格式输出：{"topics":[{"title":"标题1"},...,{"title":"标题5"}]}'

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=f"主题：{topic_direction or '技术分享'}"),
        ]

        response = await self.llm_fast.ainvoke(messages)
        usage = self._extract_usage_info(response, self.model_fast)

        try:
            content = response.content.strip()
            # 提取 JSON 部分
            if "```" in content:
                content = re.sub(r"^.*?```(?:json)?\s*", "", content, flags=re.DOTALL)
                content = re.sub(r"\s*```.*$", "", content, flags=re.DOTALL)

            json_start = content.find("{")
            json_end = content.rfind("}")
            if json_start != -1 and json_end != -1:
                content = content[json_start : json_end + 1]

            data = json.loads(content)
            return TopicsResponse(**data), usage
        except Exception as e:
            print(f"[LLM] JSON 解析失败: {e}")
            return TopicsResponse(topics=[]), usage

    def _topic_system_prompt_for(self, topic_direction: str) -> str:
        """Return a platform-aware topic prompt based on the user's task text."""
        platform = self._infer_topic_platform(topic_direction)
        if platform == "wechat_official_account":
            return self.WECHAT_TOPIC_SYSTEM_PROMPT
        if platform == "douyin":
            return self.DOUYIN_TOPIC_SYSTEM_PROMPT
        if platform == "shipinhao":
            return self.SHIPINHAO_TOPIC_SYSTEM_PROMPT
        return self.TOPIC_SYSTEM_PROMPT

    def _article_system_prompt_for(self, topic_direction: str) -> str:
        """Return a platform-aware article/draft prompt based on the user's task text."""
        platform = self._infer_topic_platform(topic_direction)
        if platform == "wechat_official_account":
            return self.WECHAT_ARTICLE_SYSTEM_PROMPT
        if platform == "douyin":
            return self.DOUYIN_ARTICLE_SYSTEM_PROMPT
        if platform == "shipinhao":
            return self.SHIPINHAO_ARTICLE_SYSTEM_PROMPT
        return self.ARTICLE_SYSTEM_PROMPT

    def _visual_system_prompt_for(self, topic_direction: str) -> str:
        """Return a platform-aware visual brief prompt based on the user's task text."""
        platform = self._infer_topic_platform(topic_direction)
        if platform == "wechat_official_account":
            return self.WECHAT_VISUAL_SYSTEM_PROMPT
        if platform == "douyin":
            return self.DOUYIN_VISUAL_SYSTEM_PROMPT
        if platform == "shipinhao":
            return self.SHIPINHAO_VISUAL_SYSTEM_PROMPT
        return self.VISUAL_SYSTEM_PROMPT

    def _infer_topic_platform(self, topic_direction: str) -> str:
        """Infer the requested publishing platform from the task text."""
        text = str(topic_direction or "").lower()
        if any(
            keyword in text
            for keyword in [
                "公众号",
                "公号",
                "微信公众号",
                "微信公号",
                "微信文章",
                "微信公众平台",
                "订阅号",
                "服务号",
                "wechat",
            ]
        ):
            return "wechat_official_account"
        if any(
            keyword in text for keyword in ["抖音", "douyin", "短视频脚本", "抖音脚本"]
        ):
            return "douyin"
        if any(keyword in text for keyword in ["视频号", "shipinhao"]):
            return "shipinhao"
        return "xiaohongshu"

    async def write_draft(
        self, topic: str, feedback: str = "", revision_count: int = 0
    ) -> Tuple[str, LLMUsageInfo]:
        """生成文章草稿（非流式）"""
        user_prompt = self._build_article_prompt(topic, feedback, revision_count)
        system_prompt = self._article_system_prompt_for(topic)

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ]

        response = await self.llm.ainvoke(messages)
        usage = self._extract_usage_info(response)

        return response.content, usage

    async def stream_write_draft_with_usage(
        self,
        topic: str,
        feedback: str = "",
        revision_count: int = 0,
        on_chunk: Optional[Callable[[str], Any]] = None,
    ) -> StreamResult:
        """流式生成文章草稿（带 token 统计）"""
        user_prompt = self._build_article_prompt(topic, feedback, revision_count)
        system_prompt = self._article_system_prompt_for(topic)

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ]

        full_content = ""
        usage = LLMUsageInfo(model=self.model)

        async for chunk in self.llm.astream(messages):
            if isinstance(chunk, AIMessageChunk):
                content = self._chunk_content_text(chunk.content)
                if content:
                    full_content += content
                    await self._emit_chunk(on_chunk, content)
                self._update_usage_from_chunk(chunk, usage)

        # 估算 token（如果 API 未返回）
        if usage.total_tokens == 0:
            usage.input_tokens = len(self.ARTICLE_SYSTEM_PROMPT + user_prompt) // 2
            usage.output_tokens = len(full_content) // 2
            usage.total_tokens = usage.input_tokens + usage.output_tokens

        return StreamResult(content=full_content, usage=usage)

    async def _emit_chunk(
        self, on_chunk: Optional[Callable[[str], Any]], content: str
    ) -> None:
        """Emit a streaming chunk to sync or async callbacks."""
        if not on_chunk or not content:
            return
        result = on_chunk(content)
        if inspect.isawaitable(result):
            await result

    def _chunk_content_text(self, content: Any) -> str:
        """Normalize LangChain streaming chunk content into text."""
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict):
                    parts.append(str(item.get("text") or item.get("content") or ""))
                else:
                    parts.append(str(item or ""))
            return "".join(parts)
        return str(content or "")

    def _parse_topic_titles(self, content: str) -> List[str]:
        """Parse streamed title text into a compact topic list."""
        text = str(content or "").strip()
        if not text:
            return []

        json_start = min(
            [idx for idx in [text.find("{"), text.find("[")] if idx >= 0], default=-1
        )
        if json_start >= 0:
            try:
                data = json.loads(text[json_start:])
                raw_topics = (
                    data.get("topics", data) if isinstance(data, dict) else data
                )
                titles = []
                for item in raw_topics or []:
                    if isinstance(item, dict):
                        titles.append(str(item.get("title") or "").strip())
                    else:
                        titles.append(str(item or "").strip())
                return [title for title in titles if title]
            except Exception:
                pass

        titles = []
        for line in text.splitlines():
            cleaned = line.strip()
            cleaned = re.sub(r"^[-*•·]\s*", "", cleaned)
            cleaned = re.sub(r"^\d+[\.\)、\)]\s*", "", cleaned)
            cleaned = cleaned.strip().strip("\"'""‘’`")
            if cleaned and not any(
                phrase in cleaned for phrase in ("以下", "标题", "选题如下", "当然")
            ):
                titles.append(cleaned)
        return titles

    def _clean_visual_label(self, text: str, max_len: int = 36) -> str:
        """清理海报 brief 中使用的短标签，尽量保留原文信息。"""
        cleaned = re.sub(r"[`*_>#\[\]（）()]", "", text)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" ：:，,。；;、-")
        if len(cleaned) > max_len:
            return cleaned[:max_len].rstrip("，,、：:") + "..."
        return cleaned

    def _split_visual_items(self, text: str) -> List[str]:
        """从原文片段中拆出模块/清单项。"""
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return []

        chunks = re.split(r"[；;\n]", text)
        if len(chunks) <= 1:
            chunks = re.split(r"[、，,]", text)

        items = []
        for chunk in chunks:
            cleaned = self._clean_visual_label(chunk)
            if len(cleaned) >= 3:
                items.append(cleaned)
        return items

    def _build_poster_briefs(
        self,
        article_content: str,
        topic_direction: str = "",
        selected_topic: str = "",
    ) -> List[str]:
        """基于原文确定性生成海报 brief，降低模型自由发挥和幻觉。"""
        platform = self._infer_topic_platform(
            "\n".join([topic_direction, selected_topic, article_content[:500]])
        )
        title = selected_topic.strip()
        if not title:
            for line in article_content.splitlines():
                match = re.match(r"^\s{0,3}#{1,3}\s+(.+)$", line)
                if match:
                    title = self._clean_visual_label(match.group(1), 24)
                    break
        if not title:
            title = self._clean_visual_label(topic_direction, 24) or "业务主题海报"

        plain_text = re.sub(r"[#>*`_\[\]()]", " ", article_content)
        source_parts = [
            self._clean_visual_label(part, 48)
            for part in re.split(r"[。！？!?；;\n]", plain_text)
            if self._clean_visual_label(part, 48)
        ]

        modules: List[str] = []
        for part in source_parts:
            if any(
                keyword in part
                for keyword in ("包括", "模块", "流程", "步骤", "清单", "阶段")
            ):
                tail = re.split(
                    r"包括[:：]?|模块[:：]?|流程[:：]?|步骤[:：]?|清单[:：]?",
                    part,
                    maxsplit=1,
                )
                modules.extend(self._split_visual_items(tail[-1]))

        if len(modules) < 3:
            for part in source_parts:
                if any(
                    keyword in part
                    for keyword in (
                        "基础",
                        "处理",
                        "开发",
                        "部署",
                        "优化",
                        "开题",
                        "提纲",
                        "文献",
                        "初稿",
                        "降重",
                        "答辩",
                    )
                ):
                    modules.append(part)

        seen = set()
        modules = [item for item in modules if not (item in seen or seen.add(item))][:5]
        if not modules:
            modules = [self._clean_visual_label(title, 24)]

        emphasis_candidates = [
            part
            for part in source_parts
            if any(
                keyword in part
                for keyword in (
                    "重点",
                    "实战",
                    "落地",
                    "避坑",
                    "转型",
                    "痛点",
                    "适合",
                    "不踩坑",
                    "核心",
                )
            )
        ]
        emphasis = self._clean_visual_label(
            emphasis_candidates[0] if emphasis_candidates else title,
            24,
        )

        selling_points = [
            part
            for part in source_parts
            if any(
                keyword in part
                for keyword in (
                    "适合",
                    "想",
                    "需要",
                    "重点",
                    "落地",
                    "系统",
                    "实战",
                    "避免",
                    "建议",
                )
            )
        ][:3]
        if not selling_points:
            selling_points = modules[:3]
        selling_points = [
            self._clean_visual_label(point, 28) for point in selling_points
        ][:3]

        module_text = "、".join(modules[:5])
        selling_text = "、".join(selling_points[:3])
        topic_label = (
            self._clean_visual_label(topic_direction, 18)
            if topic_direction
            else self._clean_visual_label(title, 18)
        )

        if platform == "wechat_official_account":
            return [
                (
                    f"公众号文章首图，主标题'{title}'，副标题围绕'{emphasis}'，"
                    f"画面只使用'{module_text}'作为信息层级，底部提示只使用'{selling_text}'，"
                    "版式为横向或竖向文章封面，克制、专业、适合朋友圈和社群转发，不使用强种草口吻和 emoji，不添加原文外信息。"
                ),
                (
                    f"公众号长文信息图，标题'{title}'，导语标签'{topic_label}'，"
                    f"中部用分段卡片展示'{module_text}'，结尾行动提示展示'{selling_text}'，"
                    "版式偏方法论/指南/案例复盘，信息清晰、留白充足、适合插入公众号正文。"
                ),
                (
                    f"公众号社群传播封面，核心观点'{emphasis}'，主标题'{title}'，"
                    f"主体拆成3-5个观点模块，只写'{module_text}'，底部只呈现'{selling_text}'，"
                    "风格稳重可信，适合知识科普、服务介绍或转发预览。"
                ),
            ]

        if platform == "douyin":
            return [
                (
                    f"抖音短视频封面，主标题'{title}'，副标题'{emphasis}'，"
                    f"画面简洁有力，重点突出'{module_text}'，"
                    "文字大且清晰，配色对比强烈，适合竖屏9:16比例，3秒内抓住注意力。"
                ),
                (
                    f"抖音直播间背景，核心信息'{title}'，强调词'{emphasis}'，"
                    f"信息精简，只展示'{selling_text}'，"
                    "风格视觉冲击力强，适合直播间场景。"
                ),
                (
                    f"抖音短视频截图模板，标题'{title}'，要点'{module_text}'，"
                    "适合教程类或对比类短视频，文字大、对比强、信息少而精。"
                ),
            ]

        if platform == "shipinhao":
            return [
                (
                    f"视频号内容封面，主标题'{title}'，副标题'{emphasis}'，"
                    f"画面展示'{module_text}'，版式稳重大方，"
                    "适合私域转发和朋友圈分享，风格可信专业。"
                ),
                (
                    f"视频号直播预约图，主题'{title}'，价值点'{selling_text}'，"
                    "设计稳重，突出信任背书，适合客户群和社群传播。"
                ),
                (
                    f"视频号社群分享图，核心观点'{emphasis}'，标题'{title}'，"
                    f"信息模块'{module_text}'，风格专业可信，适合私域传播。"
                ),
            ]

        return [
            (
                f"竖版小红书商业海报，主标题'{title}'，强调词'{emphasis}'，"
                f"模块列表只使用'{module_text}'，底部卖点只使用'{selling_text}'，"
                "版式为大标题+强调色块+模块卡片+底部勾选栏，配色蓝白强对比，使用手绘下划线和圈注强调，不添加原文外信息。"
            ),
            (
                f"竖版小红书知识清单海报，主标题'{title}'，副标签'{topic_label}'抽，"
                f"中部用卡片列表展示'{module_text}'，底部勾选栏展示'{selling_text}'，"
                "版式参考训练营课程目录海报，配色黄黑或蓝白，重点词用荧光笔下划线，不添加原文外信息。"
            ),
            (
                f"竖版小红书项目总结海报，主标题'{title}'，重点强调'{emphasis}'，"
                f"页面主体拆成3-5个信息块，只写'{module_text}'，底部用勾选图标呈现'{selling_text}'，"
                "版式为大字标题+手绘圈注+清单模块，配色绿白或米黄黑，信息密度高，不添加原文外信息。"
            ),
        ]

    async def extract_visual_points(
        self,
        article_content: str,
        topic_direction: str = "",
        selected_topic: str = "",
    ) -> Tuple[List[str], LLMUsageInfo]:
        """从文章中提取配图要点"""
        poster_briefs = self._build_poster_briefs(
            article_content=article_content,
            topic_direction=topic_direction,
            selected_topic=selected_topic,
        )
        if poster_briefs:
            return poster_briefs[:3], LLMUsageInfo(model="deterministic-poster-brief")

        truncated = (
            article_content[:1500] if len(article_content) > 1500 else article_content
        )
        visual_prompt = self._visual_system_prompt_for(
            f"{topic_direction} {selected_topic}"
        )

        messages = [
            SystemMessage(content=visual_prompt),
            HumanMessage(
                content=(
                    f"业务主题：{topic_direction or '未提供'}\n"
                    f"选题标题：{selected_topic or '未提供'}\n\n"
                    f"文章内容：\n{truncated}"
                )
            ),
        ]

        response = await self.llm_extract.ainvoke(messages)
        usage = self._extract_usage_info(response, self.model_fast)

        # 解析响应，清理编号前缀
        points = []
        for line in str(response.content).strip().split("\n"):
            line = line.strip()
            if not line or line.startswith("```"):
                continue

            cleaned = re.sub(r"^[-*•·]\s*", "", line)
            cleaned = re.sub(r"^\d+[\.\)、\)]\s*", "", cleaned)
            cleaned = re.sub(r"^(封面图?|配图\s*\d*|图片\s*\d*)[:：\-]\s*", "", cleaned)
            cleaned = cleaned.strip().strip("\"'""‘’`")

            invalid_phrases = (
                "以下",
                "好的",
                "当然",
                "由于",
                "无法",
                "请提供",
                "抱歉",
                "不能",
                "未提供",
            )
            if cleaned and not any(phrase in cleaned for phrase in invalid_phrases):
                points.append(cleaned)

        return points[:3], usage

    def _build_article_prompt(
        self, topic: str, feedback: str, revision_count: int
    ) -> str:
        """构建文章生成的用户提示"""
        if feedback and revision_count > 0:
            return f"选题：{topic}\n\n第{revision_count}次修订，修改意见：{feedback}\n\n请针对性修改。"
        return f"选题：{topic}"


# 单例实例
llm_service = LLMService()
