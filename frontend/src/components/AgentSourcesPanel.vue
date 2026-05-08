<template>
  <div class="agent-side-section agent-section-full">
    <div class="agent-side-header">
      <div>
        <div class="agent-tool-title">热点/资料来源</div>
        <p class="agent-section-subtitle">用于“今天热点、竞品参考、公开资料”这类任务。</p>
      </div>
      <button class="agent-link-btn" :disabled="trendSourceLoading" @click="$emit('refresh')">刷新</button>
    </div>

    <div class="ops-workflow-grid trend-source-grid">
      <div class="ops-step-card">
        <div class="ops-step-heading">
          <span>1</span>
          <div>
            <strong>添加来源</strong>
            <p>只添加公开、合规、你有权限使用的数据。</p>
          </div>
        </div>
        <div class="ops-form">
          <input v-model="trendSourceForm.name" class="input" placeholder="来源名称，如：行业 RSS" :disabled="trendSourceLoading" />
          <select v-model="trendSourceForm.source_type" class="input" :disabled="trendSourceLoading">
            <option value="rss">RSS 订阅</option>
            <option value="public_page">公开网页</option>
            <option value="search_api">搜索 API</option>
            <option value="mcp">MCP 外部能力</option>
          </select>
          <select v-model="trendSourceForm.platform" class="input" :disabled="trendSourceLoading">
            <option value="auto">自动识别</option>
            <option value="xiaohongshu">小红书</option>
            <option value="wechat_official_account">公众号</option>
            <option value="douyin">抖音</option>
            <option value="shipinhao">视频号</option>
            <option value="web">网页资料</option>
          </select>
          <input v-model="trendSourceForm.url" class="input" placeholder="来源地址或 API 地址" :disabled="trendSourceLoading" />
          <button
            class="btn btn-primary mcp-create-btn"
            :disabled="trendSourceLoading || !trendSourceForm.name.trim()"
            @click="$emit('createTrendSource')"
          >
            添加来源
          </button>
        </div>
      </div>

      <div class="ops-step-card ops-step-card-wide">
        <div class="ops-step-heading">
          <span>2</span>
          <div>
            <strong>已配置来源</strong>
            <p>做趋势参考时会优先使用启用的数据来源。</p>
          </div>
        </div>
        <div v-if="trendSourceLoading && trendSources.length === 0" class="loading-small">
          <div class="loading-spinner-small"></div>
        </div>
        <div v-else-if="trendSources.length === 0" class="agent-empty-inline">暂无数据来源</div>
        <div v-else class="trend-source-list">
          <div v-for="source in trendSources" :key="source.id" class="trend-source-item">
            <div class="trend-source-main">
              <div>
                <strong>{{ source.name }}</strong>
                <span>{{ getTrendSourceTypeLabel(source.source_type) }} · {{ getTrendPlatformLabel(source.platform) }}</span>
              </div>
              <span class="agent-status-badge" :class="source.status === 'active' ? 'status-success' : 'status-disabled'">
                {{ source.status === 'active' ? '启用' : '停用' }}
              </span>
            </div>
            <a v-if="source.url" :href="source.url" target="_blank" rel="noopener noreferrer" class="trend-source-url">
              {{ source.url }}
            </a>
            <p v-if="source.last_error" class="trend-source-error">{{ source.last_error }}</p>
            <div class="mcp-tool-actions">
              <button class="agent-link-btn" :disabled="trendSourceLoading" @click="$emit('toggleTrendSource', source)">
                {{ source.status === 'active' ? '停用' : '启用' }}
              </button>
              <button class="agent-link-btn" :disabled="trendSourceLoading" @click="$emit('deleteTrendSource', source)">
                删除
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
defineProps({
  trendSourceLoading: { type: Boolean, default: false },
  trendSources: { type: Array, default: () => [] },
  trendSourceForm: { type: Object, default: () => ({ name: '', source_type: 'rss', platform: 'auto', url: '' }) }
})

defineEmits([
  'createTrendSource',
  'toggleTrendSource',
  'deleteTrendSource',
  'refresh'
])

function getTrendSourceTypeLabel(sourceType) {
  return {
    rss: 'RSS',
    public_page: '公开网页',
    search_api: '搜索 API',
    mcp: 'MCP'
  }[sourceType] || sourceType || '未知来源'
}

function getTrendPlatformLabel(platform) {
  return {
    auto: '自动识别',
    xiaohongshu: '小红书',
    wechat_official_account: '公众号',
    douyin: '抖音',
    shipinhao: '视频号',
    web: '网页资料'
  }[platform] || platform || '自动识别'
}
</script>
