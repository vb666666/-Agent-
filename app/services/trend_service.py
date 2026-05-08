"""Compliant trend source fetching for content operations."""
import ipaddress
import json
import socket
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse
from xml.etree import ElementTree

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.operations import TrendSource
from app.models.user import User


ALLOWED_SOURCE_TYPES = {"rss", "public_page", "search_api", "mcp"}
ALLOWED_PLATFORMS = {"auto", "all", "xiaohongshu", "wechat_official_account", "douyin", "shipinhao"}
MAX_RESPONSE_BYTES = 2_000_000
DEFAULT_TIMEOUT_SECONDS = 10.0


@dataclass
class TrendFetchWarning:
    """A recoverable issue while fetching one trend source."""

    source_id: str
    source_name: str
    reason: str
    source_type: str = ""
    platform: str = ""

    def model_dump(self) -> Dict[str, str]:
        return {
            "source_id": self.source_id,
            "source_name": self.source_name,
            "reason": self.reason,
            "source_type": self.source_type,
            "platform": self.platform,
        }


@dataclass
class TrendFetchResult:
    """Unified trend fetch result used by Agent tools and API callers."""

    items: List[Dict[str, Any]] = field(default_factory=list)
    source_warnings: List[TrendFetchWarning] = field(default_factory=list)
    queried_sources: List[Dict[str, Any]] = field(default_factory=list)

    def model_dump(self) -> Dict[str, Any]:
        return {
            "artifact_type": "trend_reference",
            "items": self.items,
            "summary": build_trend_summary(self.items, self.source_warnings),
            "evidence_links": build_evidence_links(self.items),
            "source_health": build_source_health(self.queried_sources, self.items, self.source_warnings),
            "source_warnings": [warning.model_dump() for warning in self.source_warnings],
            "queried_sources": self.queried_sources,
            "count": len(self.items),
        }


class _TrendHTMLParser(HTMLParser):
    """Small HTML parser for page title, meta description, and candidate links."""

    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self.description = ""
        self.links: List[Dict[str, str]] = []
        self._in_title = False
        self._current_link: Optional[Dict[str, str]] = None

    def handle_starttag(self, tag: str, attrs: List[tuple[str, Optional[str]]]) -> None:
        attr_map = {key.lower(): value or "" for key, value in attrs}
        if tag.lower() == "title":
            self._in_title = True
        elif tag.lower() == "meta":
            name = attr_map.get("name", "").lower()
            prop = attr_map.get("property", "").lower()
            if name == "description" or prop == "og:description":
                self.description = attr_map.get("content", "").strip()[:500]
        elif tag.lower() == "a" and attr_map.get("href"):
            self._current_link = {"href": attr_map["href"], "text": ""}

    def handle_data(self, data: str) -> None:
        text = " ".join(str(data or "").split())
        if not text:
            return
        if self._in_title:
            self.title = f"{self.title} {text}".strip()[:240]
        if self._current_link is not None:
            self._current_link["text"] = f"{self._current_link['text']} {text}".strip()[:240]

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False
        elif tag.lower() == "a" and self._current_link is not None:
            if len(self._current_link.get("text", "")) >= 8:
                self.links.append(self._current_link)
            self._current_link = None


class TrendService:
    """Fetch configured trend sources without allowing arbitrary model-selected URLs."""

    async def fetch_trends(
        self,
        db: AsyncSession,
        user: User,
        platform: str = "auto",
        query: str = "",
        source_ids: Optional[List[str]] = None,
        limit: int = 10,
    ) -> Dict[str, Any]:
        """Fetch trends from active user-owned sources and return a safe summary."""
        normalized_platform = normalize_platform(platform)
        max_items = max(1, min(int(limit or 10), 30))
        sources = await self._load_sources(db, user, normalized_platform, source_ids)
        result = TrendFetchResult()

        for source in sources:
            result.queried_sources.append(
                {
                    "id": str(source.id),
                    "name": source.name,
                    "source_type": source.source_type,
                    "platform": source.platform,
                }
            )
            try:
                items = await self._fetch_source(source, query=query, limit=max_items)
                result.items.extend(items)
                source.last_error = ""
                result.queried_sources[-1]["status"] = "success"
                result.queried_sources[-1]["item_count"] = len(items)
            except Exception as exc:
                reason = str(exc)
                source.last_error = reason[:1000]
                result.queried_sources[-1]["status"] = "failed"
                result.queried_sources[-1]["item_count"] = 0
                result.queried_sources[-1]["last_error"] = reason
                result.source_warnings.append(
                    TrendFetchWarning(
                        source_id=str(source.id),
                        source_name=source.name,
                        reason=reason,
                        source_type=source.source_type,
                        platform=source.platform,
                    )
                )
            finally:
                source.last_checked_at = datetime.utcnow()

            if len(result.items) >= max_items:
                break

        result.items = dedupe_trend_items(result.items)[:max_items]
        return result.model_dump()

    async def _load_sources(
        self,
        db: AsyncSession,
        user: User,
        platform: str,
        source_ids: Optional[List[str]],
    ) -> List[TrendSource]:
        query = select(TrendSource).where(
            TrendSource.user_id == user.id,
            TrendSource.status == "active",
        )
        cleaned_ids = [str(item).strip() for item in (source_ids or []) if str(item).strip()]
        if cleaned_ids:
            query = query.where(TrendSource.id.in_(cleaned_ids))
        elif platform not in {"auto", "all"}:
            query = query.where(TrendSource.platform.in_(["auto", "all", platform]))
        query = query.order_by(TrendSource.updated_at.desc(), TrendSource.created_at.desc()).limit(12)
        result = await db.execute(query)
        return list(result.scalars().all())

    async def _fetch_source(self, source: TrendSource, query: str, limit: int) -> List[Dict[str, Any]]:
        source_type = normalize_source_type(source.source_type)
        if source_type == "mcp":
            return [
                {
                    "title": f"{source.name} 需要通过 MCP 搜索工具刷新",
                    "summary": "该趋势源类型为 MCP；第一版请在 MCP 能力中启用搜索工具后由 Agent 调用。",
                    "source": source.name,
                    "url": "",
                    "published_at": "",
                    "platform": source.platform or "auto",
                    "heat": {},
                    "source_type": "mcp",
                }
            ][:limit]

        url = build_url_with_params(source.url, source.params_json or {}, query)
        await validate_public_http_url(url)
        content = await fetch_text(url, headers=source.headers_json or {})
        if source_type == "rss":
            return parse_rss_items(content, source, limit)
        if source_type == "search_api":
            return parse_search_api_items(content, source, limit)
        return parse_public_page_items(content, source, url, limit)


def normalize_source_type(value: str) -> str:
    source_type = str(value or "rss").strip().lower()
    if source_type not in ALLOWED_SOURCE_TYPES:
        raise ValueError(f"不支持的数据源类型: {source_type}")
    return source_type


def normalize_platform(value: str) -> str:
    platform = str(value or "auto").strip().lower()
    aliases = {
        "公众号": "wechat_official_account",
        "微信": "wechat_official_account",
        "小红书": "xiaohongshu",
        "抖音": "douyin",
        "视频号": "shipinhao",
    }
    platform = aliases.get(platform, platform)
    return platform if platform in ALLOWED_PLATFORMS else "auto"


def build_url_with_params(url: str, params: Dict[str, Any], query: str) -> str:
    parsed = urlparse(str(url or "").strip())
    existing = dict(parse_qsl(parsed.query, keep_blank_values=True))
    merged = {**existing}
    for key, value in (params or {}).items():
        if value is None:
            continue
        merged[str(key)] = str(value).replace("{query}", str(query or ""))
    query_string = urlencode(merged)
    return urlunparse(parsed._replace(query=query_string))


async def validate_public_http_url(url: str) -> None:
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("趋势源 URL 只允许 http/https")
    if not parsed.hostname:
        raise ValueError("趋势源 URL 缺少 hostname")

    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "0.0.0.0"} or host.endswith(".local"):
        raise ValueError("趋势源 URL 不允许访问 localhost 或本地域名")

    try:
        addresses = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ValueError(f"趋势源域名无法解析: {host}") from exc

    for address in addresses:
        ip_text = address[4][0]
        try:
            ip = ipaddress.ip_address(ip_text)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            raise ValueError("趋势源 URL 不允许访问内网、回环或保留地址")


async def fetch_text(url: str, headers: Dict[str, Any]) -> str:
    safe_headers = {
        str(key): str(value)
        for key, value in (headers or {}).items()
        if str(key).lower() not in {"authorization", "cookie", "x-api-key"}
    }
    async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT_SECONDS, follow_redirects=True) as client:
        response = await client.get(url, headers=safe_headers)
        response.raise_for_status()
        content = await response.aread()
    if len(content) > MAX_RESPONSE_BYTES:
        raise ValueError("趋势源响应过大，已拒绝处理")
    return content.decode(response.encoding or "utf-8", errors="replace")


def parse_rss_items(content: str, source: TrendSource, limit: int) -> List[Dict[str, Any]]:
    try:
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError as exc:
        raise ValueError("RSS/XML 解析失败") from exc

    candidates = list(root.findall(".//item")) or list(root.findall(".//{*}entry"))
    items: List[Dict[str, Any]] = []
    for node in candidates[:limit]:
        title = first_xml_text(node, ["title"])
        link = first_xml_text(node, ["link"])
        if not link:
            link_node = node.find("link")
            link = link_node.attrib.get("href", "") if link_node is not None else ""
        summary = first_xml_text(node, ["description", "summary", "content", "{*}encoded"])
        published_at = first_xml_text(node, ["pubDate", "published", "updated", "dc:date", "{*}date"])
        if not title:
            continue
        items.append(trend_item(title, summary, source, link, published_at, {"rank": len(items) + 1}))
    return items


def first_xml_text(node: ElementTree.Element, names: Iterable[str]) -> str:
    for name in names:
        found = node.find(name)
        if found is None and not name.startswith("{"):
            found = node.find(f".//{{*}}{name}")
        if found is not None and found.text:
            return " ".join(found.text.split())[:1000]
    return ""


def parse_public_page_items(content: str, source: TrendSource, base_url: str, limit: int) -> List[Dict[str, Any]]:
    parser = _TrendHTMLParser()
    parser.feed(content[:MAX_RESPONSE_BYTES])
    items: List[Dict[str, Any]] = []
    if parser.title:
        items.append(trend_item(parser.title, parser.description, source, base_url, "", {"rank": 1}))
    seen = {parser.title}
    for link in parser.links:
        title = link.get("text", "").strip()
        if not title or title in seen:
            continue
        seen.add(title)
        items.append(
            trend_item(
                title,
                "",
                source,
                urljoin(base_url, link.get("href", "")),
                "",
                {"rank": len(items) + 1},
            )
        )
        if len(items) >= limit:
            break
    return items


def parse_search_api_items(content: str, source: TrendSource, limit: int) -> List[Dict[str, Any]]:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError("搜索 API 未返回合法 JSON") from exc

    raw_items = []
    if isinstance(payload, dict):
        for key in ["items", "results", "data", "list"]:
            value = payload.get(key)
            if isinstance(value, list):
                raw_items = value
                break
    elif isinstance(payload, list):
        raw_items = payload

    items: List[Dict[str, Any]] = []
    for raw in raw_items[:limit]:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or raw.get("name") or raw.get("headline") or "").strip()
        if not title:
            continue
        summary = str(raw.get("summary") or raw.get("description") or raw.get("snippet") or "").strip()
        url = str(raw.get("url") or raw.get("link") or "").strip()
        published_at = str(raw.get("published_at") or raw.get("published") or raw.get("date") or "").strip()
        heat = raw.get("heat") or raw.get("metrics") or {"rank": len(items) + 1}
        items.append(trend_item(title, summary, source, url, published_at, heat if isinstance(heat, dict) else {"value": heat}))
    return items


def trend_item(
    title: str,
    summary: str,
    source: TrendSource,
    url: str,
    published_at: str,
    heat: Dict[str, Any],
) -> Dict[str, Any]:
    return {
        "title": str(title or "").strip()[:240],
        "summary": str(summary or "").strip()[:600],
        "source": source.name,
        "source_id": str(source.id),
        "url": str(url or "").strip(),
        "published_at": str(published_at or "").strip()[:120],
        "platform": source.platform or "auto",
        "heat": heat or {},
        "source_type": source.source_type,
    }


def dedupe_trend_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    deduped = []
    for item in items:
        key = (str(item.get("title") or "").lower(), str(item.get("url") or "").lower())
        if key in seen or not key[0]:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def build_trend_summary(items: List[Dict[str, Any]], warnings: List[TrendFetchWarning]) -> str:
    if not items:
        if warnings:
            return "趋势源暂未返回可用内容；请检查数据来源配置或稍后重试。"
        return "没有配置可用趋势源或未找到匹配趋势。"

    lines = [f"已从合规数据源获取 {len(items)} 条趋势参考。"]
    for index, item in enumerate(items[:5], start=1):
        source = item.get("source") or "未知来源"
        lines.append(f"{index}. 《{item.get('title', '')}》 来源：{source}")
    if warnings:
        lines.append(f"另有 {len(warnings)} 个数据源暂不可用，已记录原因。")
    return "\n".join(lines)


def build_evidence_links(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    evidence: List[Dict[str, Any]] = []
    for item in items:
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        evidence.append(
            {
                "title": str(item.get("title") or "").strip()[:240],
                "url": url,
                "source": item.get("source") or "",
                "source_id": item.get("source_id") or "",
                "published_at": item.get("published_at") or "",
            }
        )
        if len(evidence) >= 10:
            break
    return evidence


def build_source_health(
    queried_sources: List[Dict[str, Any]],
    items: List[Dict[str, Any]],
    warnings: List[TrendFetchWarning],
) -> List[Dict[str, Any]]:
    item_counts: Dict[str, int] = {}
    for item in items:
        source_id = str(item.get("source_id") or "")
        if source_id:
            item_counts[source_id] = item_counts.get(source_id, 0) + 1

    warning_by_source = {warning.source_id: warning for warning in warnings}
    health: List[Dict[str, Any]] = []
    for source in queried_sources:
        source_id = str(source.get("id") or "")
        warning = warning_by_source.get(source_id)
        item_count = int(source.get("item_count") or item_counts.get(source_id, 0))
        status = str(source.get("status") or ("failed" if warning else "success"))
        if not warning and item_count == 0:
            status = "empty"
        health.append(
            {
                "source_id": source_id,
                "source_name": source.get("name") or "",
                "source_type": source.get("source_type") or "",
                "platform": source.get("platform") or "auto",
                "status": status,
                "item_count": item_count,
                "reason": warning.reason if warning else "",
            }
        )
    return health


trend_service = TrendService()
