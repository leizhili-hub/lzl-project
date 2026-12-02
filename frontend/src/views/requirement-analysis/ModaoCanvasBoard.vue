<template>
  <div class="canvas-board">
    <div class="page-header">
      <div class="header-left">
        <el-button size="small" plain @click="goBack">← 返回任务列表</el-button>
        <h2>📂 画布任务看板</h2>
      </div>
      <div class="header-right">
        <span v-if="proto" class="proto-title">{{ proto.title || ('原型 #' + protoId) }}</span>
        <el-button size="small" type="primary" plain @click="goToPipeline">📊 主流水线</el-button>
        <el-button size="small" type="success" plain @click="goToCaseMerge">🧪 用例集合</el-button>
        <el-button size="small" type="info" plain @click="startCompare"
          :loading="compareBusy" :disabled="compareBusy || smokeWaiting || !smokeScope.selectedCount"
          :title="compareHint">
          {{ compareBusy ? '⏳ 比对中…' : ('🔄 比对替换选中画布' + smokeScope.label) }}
        </el-button>
        <el-button size="small" type="warning" @click="runTaskSmokeDirect"
          :loading="busy" :disabled="smokeWaiting" :title="smokeScopeHint">
          {{ smokeWaiting ? '⏳ 冒烟生成中…' : ('🚀 生成冒烟测试' + smokeScope.label) }}
        </el-button>
        <el-button size="small" type="danger" plain @click="deleteSelectedPages"
          :loading="deletingPages"
          :disabled="deletingPages || compareBusy || smokeWaiting || !smokeScope.selectedCount"
          :title="`删除勾选的 ${smokeScope.selectedCount} 张画布（不可逆；文件夹筛选只影响查看，不影响删除范围）`">
          🗑 删除选中画布{{ smokeScope.label }}
        </el-button>
        <el-button size="small" @click="loadDetail" :loading="loading">刷新</el-button>
      </div>
    </div>

    <!-- 任务级全量运行中：全量会遍历所有画布，此时单画布提交会被后端 409 拒绝 -->
    <el-alert v-if="protoRunning" type="warning" :closable="false" show-icon class="proto-running-alert"
      :title="`该任务正在全量生成中（已运行 ${fmtElapsed(protoRunning.elapsed_sec)}）`"
      description="全量运行已经覆盖所有画布，此时单独提交某个画布会被拒绝（同一批画布重复处理只会白白消耗模型额度）。请等全量结束后再补跑；若确认线程已中断，可在提交时选择「强制重跑」。" />

    <el-tabs v-model="activeTab" class="board-tabs">
      <!-- ============ Tab1：画布任务看板（按画布独立分支） ============ -->
      <el-tab-pane label="画布任务看板" name="board">
        <!-- 文件夹筛选与全局控制条 -->
        <div class="folder-filter-bar" v-if="folderGroups.length">
          <div class="filter-controls">
            <el-select v-model="folderFilter" placeholder="按文件夹筛选" clearable size="small" style="width: 220px">
              <el-option label="全部文件夹" value="" />
              <el-option v-for="fg in folderGroups" :key="fg.path" :label="fg.path || '未分组'" :value="fg.path" />
            </el-select>
            <el-checkbox
              v-model="globalAllSelected"
              :indeterminate="globalIndeterminate"
              @change="onGlobalSelectAllChange"
              style="margin-left: 8px"
            >
              全选当前画布
            </el-checkbox>
            <el-button
              v-if="totalSelectedCount > 0"
              size="small"
              plain
              @click="onGlobalSelectAll(false)"
              style="margin-left: 8px"
            >
              清空勾选
            </el-button>
          </div>
          <span class="folder-count">
            已勾选 <b style="color: #409EFF">{{ totalSelectedCount }}</b> / 共 {{ filteredPages.length }} 个画布 ({{ folderGroups.length }} 个文件夹)
          </span>
        </div>

        <div v-if="!pages.length" class="empty-tip">
          <el-empty description="尚无画布数据，请先在主流程运行读取阶段" />
        </div>
        <div v-else class="folder-groups">
          <div v-for="fg in filteredFolderGroups" :key="fg.path || '__ungrouped__'" class="folder-group">
            <div class="folder-header">
              <div class="folder-title">
                <el-checkbox v-model="fg.allSelected" @change="onFolderSelectAll(fg)" :indeterminate="fg.indeterminate">
                  {{ fg.path || '未分组' }} ({{ fg.pages.length }})
                </el-checkbox>
              </div>
              <!-- 批量按钮的语义：作用于「本文件夹下被勾选的画布」。
                   一个都没勾时按钮整体隐藏（而不是置灰）：置灰的彩色按钮仍会被
                   误读成"点这一块＝执行这一块"，而实际执行范围取决于勾选，
                   隐藏能让"要执行就先勾画布"这件事变得没有歧义。
                   按钮上的数字就是本次会执行的画布数量，动手前即可核对。 -->
              <div class="folder-actions" v-if="fg.selectedCount">
                <span class="action-scope">将对勾选的 {{ fg.selectedCount }} 个画布执行：</span>
                <el-button size="mini" type="info" plain @click="onFolderBatchAction(fg, 'struct')">
                  🔧 结构化 ({{ fg.selectedCount }})
                </el-button>
                <el-button size="mini" type="primary" @click="onFolderBatchAction(fg, 'clarify')">
                  🔍 澄清 ({{ fg.selectedCount }})
                </el-button>
                <el-button size="mini" type="success" @click="onFolderBatchAction(fg, 'design')">
                  📐 测试设计 ({{ fg.selectedCount }})
                </el-button>
                <el-button size="mini" type="warning" @click="onFolderBatchAction(fg, 'generate-cases')">
                  📋 用例 ({{ fg.selectedCount }})
                </el-button>
              </div>
              <div class="folder-actions folder-actions--hint" v-else>
                <span class="action-scope action-scope--muted">勾选画布后可批量执行（当前未勾选）</span>
              </div>
            </div>
            <div class="canvas-grid">
              <el-card v-for="p in fg.pages" :key="p.id" class="canvas-card" shadow="hover"
                :class="{ 'is-failed': p.stage_status === 'failed', 'is-active': p.stage_status === 'extracting', 'is-selected': p.selected }">
                <el-image v-if="p.screenshot" class="card-thumb" :src="shotUrl(p.screenshot)"
                  :preview-src-list="shotPreviewList(p)" :initial-index="0" fit="contain" hide-on-click-modal lazy>
                  <template #error><div class="thumb-error">截图加载失败</div></template>
                </el-image>
                <div class="card-thumb thumb-empty" v-else>
                  <span>暂无截图</span>
                </div>
                <div class="card-head">
                  <div class="card-title">
                    <el-checkbox v-model="p.selected" @change="onCanvasSelect(p, fg)" style="margin-right: 8px" />
                    <span class="page-no">P{{ p.page_no }}</span>
                    <span class="page-name">{{ p.page_name || '未命名画布' }}</span>
                  </div>
                  <el-tag v-if="runningMap[p.id] !== undefined" type="warning" size="small" effect="dark">
                    ⏳ 生成中 {{ fmtElapsed(runningMap[p.id]) }}
                  </el-tag>
                  <el-tooltip v-if="p.stage_status === 'needs_rerun'"
                    :content="rerunInfo(p).reason" placement="top">
                    <el-tag type="warning" size="small">需重跑</el-tag>
                  </el-tooltip>
                  <el-tag v-else :type="stageMeta(p.current_stage, p.stage_status).type" size="small">
                    {{ stageMeta(p.current_stage, p.stage_status).label }}
                  </el-tag>
                </div>
                <el-progress class="card-progress" :percentage="Math.round(p.current_stage / 4 * 100)"
                  :status="p.stage_status === 'failed' ? 'exception' : ''" :stroke-width="8" />
                <div class="card-meta">
                  <span>识别摘要：{{ p.recognition_note || '无' }}</span>
                </div>
                 <div v-if="p.stage_status === 'needs_rerun'" class="card-rerun">
                   ⚠ {{ rerunInfo(p).reason }}
                 </div>
                 <div v-if="p.error_message && p.stage_status === 'failed'" class="card-error">⚠ {{ p.error_message }}</div>
                <div class="card-actions">
                  <el-button type="primary" size="small" @click="openCanvas(p)">进入当前阶段</el-button>
                  <el-button v-if="p.stage_status === 'needs_rerun'" type="warning" size="small"
                    @click="rerunCanvas(p)">↻ 重跑</el-button>
                  <el-button size="small" @click="openCanvas(p)">查看产物</el-button>
                </div>
              </el-card>
            </div>
          </div>
        </div>
      </el-tab-pane>

      <!-- ============ Tab2：跨画布用例集合 ============ -->
      <el-tab-pane label="用例集合" name="cases" lazy>
        <div class="cases-toolbar">
          <el-select v-model="caseFilter" placeholder="按画布筛选" clearable size="small" style="width: 260px">
            <el-option label="全部画布" value="all" />
            <el-option v-for="p in pages" :key="p.id" :label="(p.parent_name ? (p.parent_name + ' / ') : '') + (p.page_name || ('P' + p.page_no))"
              :value="p.id" />
          </el-select>
          <span class="cases-count">共 {{ filteredCases.length }} 条正式用例 / {{ filteredSmoke.length }} 条冒烟</span>
          <el-button type="warning" size="small" :loading="busy" :disabled="smokeWaiting"
            style="margin-left: auto" :title="smokeScopeHint" @click="runTaskSmokeDirect">
            {{ smokeWaiting ? '⏳ 冒烟生成中…' : ('🚀 生成冒烟测试' + smokeScope.label) }}
          </el-button>
        </div>

        <el-alert v-if="smokeWaiting" type="info" :closable="false" show-icon
          title="冒烟测试生成中（预计 2-5 分钟），完成后会自动提示并替换下方清单"
          description="正在逐个画布生成候选用例并做全局统筹（整个需求链接上限 60 条）。下方若已有内容，那是上一次的结果，请以「生成于」时间为准。期间可离开此页，回来仍会自动跟踪进度。"
          style="margin-bottom: 12px" />

        <el-empty v-if="!filteredCases.length && !filteredSmoke.length" description="尚无任何用例产物" />
        <div v-else class="cases-wrap">
          <el-collapse v-model="caseGroups" accordion>
            <el-collapse-item v-for="grp in groupedCases" :key="grp.key" :name="grp.key" :title="grp.title">
              <el-table :data="grp.items" size="small" border stripe max-height="520">
                <el-table-column type="index" width="48" />
                <el-table-column prop="module" label="模块" width="160" />
                <el-table-column label="用例标题" min-width="220">
                  <template #default="{ row }">{{ row.title || '未命名用例' }}</template>
                </el-table-column>
                <el-table-column prop="precondition" label="前置条件" min-width="160" show-overflow-tooltip />
                <el-table-column label="步骤数" width="90" align="center">
                  <template #default="{ row }">{{ row.steps || 0 }}</template>
                </el-table-column>
                <el-table-column label="来源画布" width="180" show-overflow-tooltip>
                  <template #default="{ row }">{{ row.sourceCanvas }}</template>
                </el-table-column>
              </el-table>
            </el-collapse-item>
          </el-collapse>

          <div v-if="filteredSmoke.length" class="smoke-block">
            <div class="smoke-head">
              <h4>冒烟测试用例<span v-if="smokeMeta.has" class="smoke-meta">（共 {{ filteredSmoke.length }} 条<template v-if="smokeMeta.suggested"> / AI 建议 {{ smokeMeta.suggested }} 条</template>）</span>
                <span v-if="smokeMeta.generatedAt" class="smoke-time">生成于 {{ smokeMeta.generatedAt }}</span>
                <span v-if="smokeMeta.editedAt" class="smoke-time">最后编辑 {{ smokeMeta.editedAt }}</span>
                <el-tag v-if="smokeMeta.coverage" size="small" effect="plain" class="coverage-tag"
                  :type="smokeMeta.coverage.missing.length ? 'warning' : 'success'">
                  本次变更点覆盖 {{ smokeMeta.coverage.covered }}<template v-if="smokeMeta.coverage.total">/{{ smokeMeta.coverage.total }}</template>
                </el-tag>
                <el-tag v-if="smokeMeta.coverage && smokeMeta.coverage.kept" size="small" type="info"
                  effect="plain" class="coverage-tag">
                  清单内保留 {{ smokeMeta.coverage.kept }} 个需求点
                </el-tag>
              </h4>
              <div class="smoke-head-actions">
                <el-button size="small" type="primary" plain :loading="exportingSmoke" @click="exportSmokeZentao">
                  📥 导出到禅道 (CSV·UTF-8)
                </el-button>
              </div>
            </div>
            <el-alert v-if="smokeMeta.coverage && smokeMeta.coverage.missing.length" type="warning"
              :closable="false" show-icon class="coverage-alert"
              :title="`${smokeMeta.coverage.missing.length} 个需求点未被冒烟覆盖，建议补充普通用例或人工确认`">
              <div v-for="m in smokeMeta.coverage.missing.slice(0, 6)" :key="m.point_id" class="miss-item">
                {{ m.point_id }}：{{ m.point_text }}
              </div>
              <div v-if="smokeMeta.coverage.missing.length > 6" class="miss-item">
                …… 另有 {{ smokeMeta.coverage.missing.length - 6 }} 个
              </div>
            </el-alert>
            <el-alert v-if="smokeMeta.truncated" type="warning" :closable="false" show-icon
              title="候选超出 60 条上限，已按画布均衡截断（每个画布均保留代表用例），部分需求点的验证未进入清单"
              style="margin-bottom: 8px" />
            <el-table :data="filteredSmoke" size="small" border stripe max-height="360">
              <el-table-column type="index" width="48" />
              <el-table-column label="用例标题" min-width="240">
                <template #default="{ row }">
                  <span>{{ row.title || '未命名用例' }}</span>
                  <el-tag v-if="row.verifyPoint" size="small" type="info" effect="plain" class="vp-tag">{{ row.verifyPoint }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="测试步骤" min-width="300" show-overflow-tooltip>
                <template #default="{ row }">{{ row.steps }}</template>
              </el-table-column>
              <el-table-column label="预期结果" min-width="220" show-overflow-tooltip>
                <template #default="{ row }">{{ row.expected }}</template>
              </el-table-column>
              <el-table-column label="来源画布" width="160" show-overflow-tooltip>
                <template #default="{ row }">{{ row.sourceCanvas }}</template>
              </el-table-column>
              <el-table-column label="操作" width="140" align="center" fixed="right">
                <template #default="{ row }">
                  <el-button size="small" type="primary" plain :disabled="!canEditSmoke" @click="openSmokeEdit(row)">修改</el-button>
                  <el-button size="small" type="danger" plain :disabled="!canEditSmoke" @click="deleteSmokeCase(row)">删除</el-button>
                </template>
              </el-table-column>
            </el-table>
            <div v-if="!canEditSmoke" class="smoke-edit-hint">
              ⚠️ 当前为画布级历史冒烟产物，逐条删除 / 修改需先重新生成任务级冒烟清单；导出功能不受影响。
            </div>
          </div>
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- ============ 单画布详情抽屉 ============ -->
    <el-drawer :title="focused && ((focused.parent_name ? (focused.parent_name + ' / ') : '') + 'P' + focused.page_no + ' ' + (focused.page_name || '未命名画布')) + ' · 单画布流水线'"
      v-model="drawerVisible" size="62%" direction="rtl" @closed="focused = null">
      <div v-if="focused" class="canvas-detail" v-loading="_fullLoading" element-loading-text="正在加载画布详细产物...">
        <el-alert type="info" :closable="false" show-icon
          :title="`当前阶段：${stageMeta(focused.current_stage, focused.stage_status).label}`"
          :description="`单画布模式：每点击一次下方按钮只会对「P${focused.page_no} ${focused.page_name || '未命名画布'}」这一个画布生效，不影响其他画布（原型允许同名画布，以 P 页码区分）。`" />

        <el-alert v-if="focused && runningMap[focused.id] !== undefined" type="warning" :closable="false" show-icon
          :title="`该画布正在生成中（已运行 ${fmtElapsed(runningMap[focused.id])}）`"
          description="重复提交不会加快进度，只会让同一画布并行跑多份、重复消耗模型额度并互相覆盖产物。请等待完成；若确认线程已中断（如容器重启），可在提交时选择「强制重跑」。" />
        <el-alert v-if="focused.stage_status === 'needs_rerun'" type="warning" :closable="false" show-icon
          class="rerun-alert"
          :title="`需重跑：${rerunInfo(focused).reason}`"
          description="点下方对应阶段按钮重跑本画布；跑完后该标记会自动清除。" />

        <div class="detail-actions">
          <el-button size="small" :loading="busy" @click="runCanvasStage('struct', focused)">🔧 结构化</el-button>
          <el-button size="small" :loading="busy" @click="runCanvasStage('clarify', focused)">🔍 澄清</el-button>
          <el-button size="small" :loading="busy" @click="runCanvasStage('design', focused)">📐 测试设计</el-button>
          <el-button size="small" type="primary" :loading="busy" @click="runCanvasStage('generate-cases', focused)">📋 生成用例</el-button>
        </div>

        <el-steps :active="focused.current_stage" align-center finish-status="success" class="detail-steps">
          <el-step title="读取" />
          <el-step title="通读" />
          <el-step title="澄清/设计" />
          <el-step title="用例" />
        </el-steps>

        <div v-if="focused.screenshot || (focused.screenshot_segments && parseArr(focused.screenshot_segments).length)" class="detail-shot">
          <h5>📷 画布截图</h5>
          <el-image
            :src="shotUrl(focused.screenshot)"
            :preview-src-list="shotPreviewList(focused)"
            fit="contain"
            style="width: 100%; max-height: 320px; background: #f5f7fa; border-radius: 6px;"
            :initial-index="0"
            hide-on-click-modal
          />
          <div v-if="parseArr(focused.screenshot_segments).length > 1" class="shot-segs">
            <span>该画布被拆分为 {{ parseArr(focused.screenshot_segments).length }} 段，点击图片可逐段查看</span>
          </div>
        </div>

        <!-- 画布级产物：查看 / 编辑（保存后自动重算任务级合并视图） -->
        <CanvasArtifactCard title="需求摘要与模块拆分" icon="📄" kind="text"
          field="page_summary" :raw="focused.page_summary"
          :proto-id="protoId" :page-id="focused.id"
          :class="{ 'stage-current': focused.current_stage === 1 }"
          @saved="onArtifactSaved" />

        <CanvasArtifactCard title="需求澄清" icon="❓" kind="clarify"
          field="page_clarification" :raw="focused.page_clarification"
          :proto-id="protoId" :page-id="focused.id"
          :class="{ 'stage-current': focused.current_stage === 2 }"
          @saved="onArtifactSaved" />

        <CanvasArtifactCard title="测试点" icon="🧩" kind="json"
          field="page_testpoints_json" :raw="focused.page_testpoints_json"
          :proto-id="protoId" :page-id="focused.id"
          :class="{ 'stage-current': focused.current_stage === 3 }"
          @saved="onArtifactSaved" />

        <CanvasArtifactCard title="正式用例" icon="🧪" kind="json"
          field="page_testcases_json" :raw="focused.page_testcases_json"
          :proto-id="protoId" :page-id="focused.id"
          :class="{ 'stage-current': focused.current_stage === 3 }"
          @saved="onArtifactSaved" />

        <CanvasArtifactCard title="冒烟测试用例" icon="🔥" kind="json"
          field="page_smoke_json" :raw="focused.page_smoke_json"
          :proto-id="protoId" :page-id="focused.id"
          :class="{ 'stage-current': focused.current_stage === 4 }"
          @saved="onArtifactSaved" />
      </div>
    </el-drawer>

    <!-- 冒烟用例逐条编辑（写回 prototype.smoke_json，覆盖式保存） -->
    <el-dialog v-model="smokeEditVisible" title="✏️ 修改冒烟用例" width="660px"
      :close-on-click-modal="false">
      <el-form label-width="90px" size="small">
        <el-form-item label="用例标题">
          <el-input v-model="smokeEditForm.title" placeholder="这一步要执行的动作" />
        </el-form-item>
        <el-form-item label="测试步骤">
          <el-input v-model="smokeEditForm.steps" type="textarea" :rows="4"
            placeholder="用 → 连接的操作串，例如：用 vivo 渠道会员账号登录 → 观察是否进入引导" />
        </el-form-item>
        <el-form-item label="预期结果">
          <el-input v-model="smokeEditForm.expected" type="textarea" :rows="3"
            placeholder="走通后看到什么：去向页面 / 弹出的内容 / 数据结果，可判定" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button size="small" @click="smokeEditVisible = false">取消</el-button>
        <el-button size="small" type="primary" :loading="savingSmoke" @click="saveSmokeEdit">保存</el-button>
      </template>
    </el-dialog>

    <!-- 画布局部比对：差异弹窗人工确认后才允许替换（不写库的一步在后端） -->
    <el-dialog v-model="compareDialogVisible" title="🔄 比对结果 · 确认要替换的画布"
      width="1080px" top="6vh" :close-on-click-modal="false">
      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 10px"
        title="比对基于当前需求链接重新读取（零模型调用），仅分析勾选的画布；确认后才会写库"
        :description="`共比对 ${compareItems.length} 张画布，其中 ${compareChangedCount} 张检测到变化；本次读取到 ${compareNewCount} 页 / 库中 ${compareDbCount} 页。只替换下方勾选且判定有变化的画布；其余画布、任务级全局产物（需求摘要/澄清/用例/冒烟）均不动。替换后请重跑这些画布的结构化及后续步骤。`" />
      <el-alert v-if="compareUnreliable" type="error" :closable="false" show-icon
        style="margin-bottom: 10px" title="本次读取可能不完整，差异判定仅供参考"
        description="检测到原型 SPA 渲染异常 / 读取页数少于库中记录 / 重复截图告警：新截图可能不是真实画布内容，「有变化」可能是假阳性。因此下方默认不勾选任何画布，请逐张核对新旧截图预览，确认无误后再手动勾选替换；必要时先配置任务级 Cookie 再重新比对。" />
      <el-alert v-if="compareWarnings.length" type="warning" :closable="false" show-icon
        style="margin-bottom: 10px" title="比对提示">
        <template #default>
          <div v-for="(w, i) in compareWarnings" :key="i" style="line-height: 1.6">· {{ w }}</div>
        </template>
      </el-alert>
      <el-table :data="compareItems" size="small" border max-height="440">
        <el-table-column width="50" align="center">
          <template #default="{ row }">
            <el-checkbox v-model="row._checked"
              :disabled="!row.changed || (row.matched_by === 'ambiguous' && !row._chosen)" />
          </template>
        </el-table-column>
        <el-table-column label="画布" width="170">
          <template #default="{ row }">
            <div style="font-weight: 600">P{{ row.page_no }} {{ row.page_name || '未命名' }}</div>
            <div style="font-size: 11px; color: #909399; margin-top: 3px">对齐：{{ matchedLabel(row.matched_by) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="判定" width="130">
          <template #default="{ row }">
            <el-tag v-if="row.changed" type="danger" size="small" effect="dark">有变化</el-tag>
            <el-tag v-else type="info" size="small">无变化</el-tag>
            <div style="font-size: 11px; color: #909399; margin-top: 4px">
              截图{{ row.shot_changed === true ? '变' : row.shot_changed === false ? '未变' : '未知' }} ·
              文本{{ row.text_changed ? '变' : '未变' }}
            </div>
            <div style="font-size: 11px; color: #909399">依据 {{ basisLabel(row.basis) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="旧图 / 新图" width="240">
          <template #default="{ row }">
            <div style="display: flex; gap: 8px; align-items: flex-start">
              <div style="flex: 1; text-align: center">
                <div style="font-size: 11px; color: #909399">旧</div>
                <el-image v-if="row.old_screenshot" :src="shotUrl(row.old_screenshot)"
                  :preview-src-list="[shotUrl(row.old_screenshot)]" fit="contain"
                  style="width: 100%; height: 88px; border: 1px solid #EBEEF5; border-radius: 4px" />
                <span v-else style="font-size: 11px; color: #C0C4CC">无截图</span>
              </div>
              <div style="flex: 1; text-align: center">
                <div style="font-size: 11px; color: #909399">新</div>
                <el-image v-if="row.new_screenshot" :src="shotUrl(row.new_screenshot)"
                  :preview-src-list="[shotUrl(row.new_screenshot)]" fit="contain"
                  style="width: 100%; height: 88px; border: 1px solid #EBEEF5; border-radius: 4px" />
                <span v-else style="font-size: 11px; color: #C0C4CC">无截图</span>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="说明 / 手动映射" min-width="220">
          <template #default="{ row }">
            <div style="font-size: 12px; line-height: 1.5">{{ row.reason }}</div>
            <div v-if="row.matched_by === 'ambiguous'" style="margin-top: 6px">
              <el-select v-model="row._chosen" size="small" placeholder="选择对应的新画布" style="width: 100%">
                <el-option v-for="c in row.candidates" :key="c.page_no"
                  :label="`P${c.page_no} ${c.page_name}`" :value="c.page_no" />
              </el-select>
            </div>
            <div v-if="row.old_text_len || row.new_text_len"
              style="font-size: 11px; color: #909399; margin-top: 4px">
              文本长度 {{ row.old_text_len }} → {{ row.new_text_len }}
            </div>
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <span style="float: left; font-size: 12px; color: #909399; line-height: 32px">
          已选 <b style="color: #409EFF">{{ compareCheckedCount }}</b> 张待替换
        </span>
        <el-button size="small" @click="compareDialogVisible = false">取消</el-button>
        <el-button size="small" type="danger" :loading="compareReplacing"
          :disabled="!compareCheckedCount" @click="confirmCompareReplace">
          替换选中的 {{ compareCheckedCount }} 张画布
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script>
import request from '@/utils/api'
import CanvasArtifactCard from './CanvasArtifactCard.vue'

export default {
  name: 'ModaoCanvasBoard',
  components: { CanvasArtifactCard },
  data() {
    return {
      protoId: this.$route.params.id,
      proto: null,
      pages: [],
      activeTab: 'board',
      loading: false,
      busy: false,
      drawerVisible: false,
      focused: null,
      caseFilter: 'all',
      caseGroups: '',
      pollTimer: null,
      // 轮询世代号：stopPoll 递增后，任何在途 tick 都不会再排下一次
      pollGen: 0,
      folderFilter: '',
      // 待写回服务端的勾选变更 {pageId: bool}；合并成一次请求。
      // 同时用于 loadDetail 时"不被轮询覆盖"，见 loadDetail 里的注释。
      pendingSelection: {},
      _selTimer: null,
      // 首屏走 ?light=1 轻量接口；这两个标记控制"是否已补拉过全量详情"，
      // 一旦补拉过，后续轮询也必须用全量，避免把抽屉/用例集合刚拿到的大字段清掉。
      _fullLoaded: false,
      _fullLoading: false,
      // 冒烟直通车生成中标记：后端是独立线程跑、不改变 proto.status，
      // 前端靠 work_log 里「冒烟直通车完成」的出现判断结束，期间保持轮询并显示进度提示。
      smokeWaiting: false,
      _smokeWaitStart: 0,
      _smokeDoneMark: 0,
      // 冒烟清单逐条编辑 / 导出（写回 smoke_json，覆盖式保存）
      exportingSmoke: false,
      savingSmoke: false,
      smokeEditVisible: false,
      // 指向 proto.smoke_json.smoke_testcases 的原始下标，避免按画布筛选后定位错行
      smokeEditIndex: -1,
      smokeEditForm: { title: '', steps: '', expected: '' },
      _polling: false,
      pollFailCount: 0,
      // 正在运行的画布（后端进程内锁快照 [{page_id, action, elapsed_sec}]）。
      // 用途：① 画布卡片显示「生成中 已 X 分」；② runCanvasStage 提交前拦截重复提交。
      // 背景：proto 100（2026-11-13）同一画布被 4~7 条线程并行跑，2/3 的模型调用是重复的。
      runningPages: [],
      // 任务级（全量/选中联合）运行中：此时单画布提交会被后端 409 拒绝（全量已覆盖该画布）
      protoRunning: null,
      // 画布局部比对 / 替换：比对是纯读（后端异步），差异弹窗人工确认后才写库
      compareBusy: false,
      compareId: '',
      compareDialogVisible: false,
      compareItems: [],
      compareWarnings: [],
      compareReplacing: false,
      compareTimer: null,
      _compareStartAt: 0,
      // 读取可靠性：链接需登录/cookie 时 SPA 可能不渲染，截图差异是假阳性
      compareUnreliable: false,
      compareNewCount: 0,
      compareDbCount: 0,
      deletingPages: false,
    }
  },
  computed: {
    // {pageId: 已运行秒数}
    runningMap() {
      const map = {}
      for (const r of this.runningPages || []) map[r.page_id] = r.elapsed_sec || 0
      return map
    },
    filteredCases() {
      return this.allCases.filter(c => this.caseFilter === 'all' || c.sourceCanvasId === this.caseFilter)
    },
    filteredSmoke() {
      return this.allSmoke.filter(c => this.caseFilter === 'all' || c.sourceCanvasId === this.caseFilter)
    },
    // 只有任务级全局清单（proto.smoke_json）支持逐条删除 / 修改：
    // 画布级 page_smoke_json 是历史产物，写回路径不同，仅开放导出。
    hasGlobalSmoke() {
      return !!this.globalSmoke
    },
    canEditSmoke() {
      return this.hasGlobalSmoke && !this.smokeWaiting && !this.busy
    },
    groupedCases() {
      const map = new Map()
      for (const c of this.filteredCases) {
        const key = c.module || '未分类'
        if (!map.has(key)) {
          map.set(key, {
            key,
            title: '📁 ' + key + `（${this.filteredCases.filter(x => (x.module || '未分类') === key).length} 条）`,
            items: [],
          })
        }
        map.get(key).items.push(c)
      }
      return Array.from(map.values())
    },
    allCases() {
      const out = []
      for (const p of this.pages) {
        const source = this.canvasLabel(p)
        for (const tc of this.parseArr(p.page_testcases_json)) {
          const inner = tc.testcase || tc
          out.push({
            module: tc.module || inner.module || '',
            title: inner.title || inner.name || inner.case_name || '',
            precondition: inner.precondition || inner.pre_condition || '',
            steps: Array.isArray(inner.steps) ? inner.steps.length : (inner.steps ? 1 : 0),
            sourceCanvas: source,
            sourceCanvasId: p.id,
          })
        }
      }
      return out
    },
    globalSmoke() {
      // 任务级冒烟直通车产物：整个需求链接一份全局清单（≤60 条），存 prototype.smoke_json。
      // 存在即优先展示（用户决策：任务级运行不保留单画布冒烟产物）。
      try {
        const g = JSON.parse((this.proto && this.proto.smoke_json) || '{}')
        if (Array.isArray(g.smoke_testcases) && g.smoke_testcases.length) {
          return g.smoke_testcases.map((tc, i) => {
            const inner = tc.testcase || tc
            return {
              // 原始下标：删除/修改要精确写回 smoke_json 的对应元素，
              // 不能按展示序号定位（按画布筛选后序号会错位）。
              _rawIndex: i,
              title: inner.title || inner.name || inner.case_name || '',
              steps: inner.test_steps || inner.steps || '',
              expected: inner.pass_criteria || inner.expected || '',
              // 导出禅道 CSV 需要的附加字段（编辑时不展示，但必须原样保留）
              module: inner.module || tc.module || '',
              priority: inner.priority || tc.priority || 'P0',
              precondition: inner.precondition || tc.precondition || '',
              sourceCanvas: inner._source_page || '',
              sourceCanvasId: inner._source_pid || null,
              // verify_point 带 P{页码}- 前缀是为了全局唯一，展示时去掉，避免干扰阅读
              verifyPoint: inner.verify_point && inner.verify_point !== 'MAIN_FLOW'
                ? String(inner.verify_point).replace(/^P\d+-/, '') : '',
            }
          })
        }
      } catch (e) { /* smoke_json 为空或旧结构时回退画布级聚合 */ }
      return null
    },
    allSmoke() {
      const global = this.globalSmoke
      if (global) return global
      const out = []
      for (const p of this.pages) {
        const source = this.canvasLabel(p)
        for (const tc of this.parseArr(p.page_smoke_json)) {
          const inner = tc.testcase || tc
          out.push({
            title: inner.title || inner.name || inner.case_name || '',
            steps: inner.test_steps || inner.steps || '',
            expected: inner.pass_criteria || inner.expected || '',
            sourceCanvas: source,
            sourceCanvasId: p.id,
            verifyPoint: inner.verify_point && inner.verify_point !== 'MAIN_FLOW' ? inner.verify_point : '',
          })
        }
      }
      return out
    },
    smokeMeta() {
      // 冒烟元数据：条数（suggested/truncated）+ 需求点覆盖（requirement_coverage）。
      // 有任务级全局清单时读全局 overview，否则聚合各画布 overview。
      if (this.globalSmoke) {
        try {
          const ov = JSON.parse((this.proto && this.proto.smoke_json) || '{}').smoke_overview
          if (ov) {
            const c = ov.requirement_coverage
            return {
              has: true,
              suggested: Number(ov.suggested_count) || 0,
              truncated: !!ov.truncated,
              generatedAt: ov.generated_at || '',
              editedAt: ov.last_edited_at || '',
              coverage: c ? {
                total: Number(c.total_points) || 0,
                covered: Number(c.covered_points) || 0,
                kept: Number(c.kept_points) || 0,
                missing: Array.isArray(c.missing) ? c.missing : [],
              } : null,
            }
          }
        } catch (e) { /* 忽略，走画布级聚合 */ }
      }
      let suggested = 0, truncated = false, has = false
      let covTotal = 0, covCovered = 0, missing = [], hasCov = false
      for (const p of this.pages) {
        if (this.caseFilter !== 'all' && p.id !== this.caseFilter) continue
        try {
          const v = JSON.parse(p.page_smoke_json || '{}')
          const ov = v && v.smoke_overview
          if (ov) {
            has = true
            suggested += Number(ov.suggested_count) || 0
            truncated = truncated || !!ov.truncated
            const c = ov.requirement_coverage
            if (c) {
              hasCov = true
              covTotal += Number(c.total_points) || 0
              covCovered += Number(c.covered_points) || 0
              if (Array.isArray(c.missing)) missing = missing.concat(c.missing)
            }
          }
        } catch (e) { /* 非对象结构（如旧数据为数组）跳过 */ }
      }
      return {
        has, suggested, truncated,
        coverage: hasCov ? { total: covTotal, covered: covCovered, missing } : null,
      }
    },
    folderGroups() {
      const map = new Map()
      for (const p of this.pages) {
        const folder = (p.folder || '').trim()
        if (!map.has(folder)) {
          map.set(folder, { path: folder, pages: [], allSelected: false, indeterminate: false, selectedCount: 0 })
        }
        map.get(folder).pages.push(p)
      }
      for (const fg of map.values()) {
        const selected = fg.pages.filter(p => p.selected).length
        fg.selectedCount = selected
        fg.allSelected = selected === fg.pages.length && fg.pages.length > 0
        fg.indeterminate = selected > 0 && selected < fg.pages.length
      }
      return Array.from(map.values()).sort((a, b) => (a.path || '').localeCompare(b.path || ''))
    },
    filteredFolderGroups() {
      if (!this.folderFilter) return this.folderGroups
      return this.folderGroups.filter(fg => fg.path === this.folderFilter)
    },
    filteredPages() {
      if (!this.folderFilter) return this.pages
      return this.pages.filter(p => (p.folder || '').trim() === this.folderFilter)
    },
    totalSelectedCount() {
      return (this.filteredPages || []).filter(p => p.selected).length
    },
    globalAllSelected: {
      get() {
        const pages = this.filteredPages || []
        return pages.length > 0 && pages.every(p => p.selected)
      },
      set(val) {
        this.onGlobalSelectAll(val)
      }
    },
    globalIndeterminate() {
      const selected = this.totalSelectedCount
      const total = (this.filteredPages || []).length
      return selected > 0 && selected < total
    },
    // 生成冒烟的作用域：看板上勾选了哪些画布，就只对这些画布生成。
    // 数据库 selected 默认 True ⇒ 新任务默认全选 ⇒ 不传 page_ids，保持「整条需求链接」原行为。
    // 这里用 this.pages（全量）而非 filteredPages：文件夹筛选只影响查看，
    // 不该悄悄改变生成范围；真正决定范围的是每个画布自己的勾选框。
    smokeScope() {
      const pages = this.pages || []
      const selected = pages.filter(p => p.selected)
      const structured = selected.filter(p => (p.current_stage || 0) >= 1)
      const isAll = pages.length > 0 && selected.length === pages.length
      return {
        total: pages.length,
        selectedCount: selected.length,
        structuredCount: structured.length,
        ids: selected.map(p => p.id),
        isAll,
        // 按钮文字：部分勾选时带上数量，默认全选不加噪
        label: (!isAll && selected.length) ? ` (已勾 ${selected.length})` : '',
      }
    },
    smokeScopeHint() {
      const s = this.smokeScope
      if (!s.total) return '尚未读取到画布，请先刷新'
      if (s.isAll) {
        return `默认对全部 ${s.total} 个画布生成；如需只生成部分，请到「画布任务看板」取消勾选后重试`
      }
      if (!s.selectedCount) return '当前未勾选任何画布，请先到「画布任务看板」勾选要生成的画布'
      return `将仅对勾选的 ${s.selectedCount} 个画布生成（其中 ${s.structuredCount} 个已完成结构化），未勾选的画布不纳入`
    },
    isRunning() {
      const protoBusy = Boolean(
        this.proto && ['extracting', 'structuring', 'clarifying', 'designing'].includes(this.proto.status)
      )
      const pageBusy = Array.isArray(this.pages) && this.pages.some(p => p && p.stage_status === 'extracting')
      return protoBusy || pageBusy
    },
    compareHint() {
      const s = this.smokeScope
      if (!s.total) return '尚未读取到画布，请先刷新'
      if (!s.selectedCount) return '请先在「画布任务看板」勾选要比对的画布'
      return `将用当前需求链接重新读取并比对勾选的 ${s.selectedCount} 张画布（零模型调用、不写库），确认差异后才替换`
    },
    compareChangedCount() {
      return (this.compareItems || []).filter(x => x.changed).length
    },
    compareCheckedCount() {
      return (this.compareItems || []).filter(x => x._checked).length
    },
  },
  watch: {
    // 切到「用例集合」tab 时才需要逐页用例产物（allCases/allSmoke 会遍历
    // page_testcases_json / page_smoke_json），首屏 light 模式不含这些字段，
    // 因此在这里按需补拉全量详情。
    activeTab(val) {
      if (val === 'cases') this.ensureFullDetail()
    }
  },
  mounted() {
    // protoId 必须是数字 pk；非数字（如 'new'）说明入口错误，跳过 loadDetail 避免 404 报错
    if (this.protoId && !isNaN(Number(this.protoId))) {
      this.loadDetail()
    }
  },
  beforeDestroy() {
    this.stopPoll()
    // 离开页面时停掉比对轮询，避免组件已销毁还在发请求
    if (this.compareTimer) {
      clearTimeout(this.compareTimer)
      this.compareTimer = null
    }
    // 防抖没到点就离开页面时，必须补一次写回，否则最后一次勾选会丢
    if (this._selTimer) {
      clearTimeout(this._selTimer)
      this._selTimer = null
      this.flushSelectionSave()
    }
  },
  methods: {
    // ---------- 画布局部比对 / 替换 ----------
    matchedLabel(v) {
      return ({
        item_cid: '画布唯一ID', page_no_name: '页码+名称', name_unique: '名称唯一',
        ambiguous: '同名需手选', not_found: '未找到', no_baseline: '缺旧基线',
      })[v] || v || '-'
    },
    basisLabel(v) {
      return ({
        screenshot_sha256: '截图哈希', text_fallback: '文本指纹(截图哈希缺失)', none: '不适用',
      })[v] || v || '-'
    },
    async startCompare() {
      const s = this.smokeScope
      if (!s.selectedCount) {
        this.$message.warning('请先在「画布任务看板」勾选要比对的画布')
        return
      }
      try {
        await this.$confirm(
          `将用当前需求链接重新读取原型（零模型调用、不写库），比对勾选的 ${s.selectedCount} 张画布有无变化。\n\n` +
          `读取会逐页扫描整个链接（约 3-5 分钟），但只分析这 ${s.selectedCount} 张；比对完成后会弹出差异清单，由你确认后才替换。`,
          '比对选中画布', { type: 'info', confirmButtonText: '开始比对', cancelButtonText: '取消' }
        )
      } catch (e) {
        return
      }
      this.compareBusy = true
      this.compareId = ''
      try {
        const res = await request({
          url: `${this.base()}/${this.protoId}/compare-pages/`,
          method: 'post',
          data: { page_ids: s.ids },
        })
        this.compareId = res.data.compare_id
        this._compareStartAt = Date.now()
        this.$message({
          type: 'success', duration: 6000, showClose: true,
          message: res.data.message || '已提交比对，正在轻量重读当前需求链接…',
        })
        this.pollCompare()
      } catch (e) {
        this.compareBusy = false
        this.$message.error('提交比对失败：' + (e.response?.data?.detail || e.message))
      }
    },
    pollCompare() {
      if (this.compareTimer) {
        clearTimeout(this.compareTimer)
        this.compareTimer = null
      }
      const tick = async () => {
        if (!this.compareBusy || !this.compareId) return
        if (Date.now() - this._compareStartAt > 10 * 60 * 1000) {
          this.compareBusy = false
          this.$message.error('比对超时（10 分钟），请检查链接是否可访问后重试')
          return
        }
        try {
          const res = await request({
            url: `${this.base()}/${this.protoId}/compare-pages/`,
            method: 'get',
            params: { compare_id: this.compareId },
          })
          const d = res.data
          if (d.status === 'done') {
            this.compareBusy = false
            this.compareUnreliable = !!d.unreliable
            this.compareNewCount = d.new_page_count || 0
            this.compareDbCount = d.db_page_count || 0
            this.compareItems = (d.items || []).map(x => ({
              ...x,
              // 读取不可靠时一律不自动勾选，避免把空白页误判成「有变化」而误替换
              _checked: !!x.changed && !d.unreliable,
              _chosen: x.matched_by === 'ambiguous' ? null : (x.new_page_no || null),
            }))
            this.compareWarnings = d.warnings || []
            this.compareDialogVisible = true
            if (!this.compareChangedCount) {
              this.$message.info('比对完成：勾选的画布都没有检测到变化，无需替换')
            }
            return
          }
          if (d.status === 'failed') {
            this.compareBusy = false
            this.$message.error('比对失败：' + (d.error || '未知错误'))
            return
          }
        } catch (e) {
          // 单次轮询失败不中断（后端刚重启/网络抖动），继续等下一轮
        }
        this.compareTimer = setTimeout(tick, 2000)
      }
      this.compareTimer = setTimeout(tick, 2500)
    },
    async confirmCompareReplace() {
      const chosen = (this.compareItems || []).filter(x => x._checked)
      if (!chosen.length) {
        this.$message.warning('请勾选要替换的画布')
        return
      }
      const mapping = {}
      for (const x of chosen) {
        if (x.matched_by === 'ambiguous') {
          if (!x._chosen) {
            this.$message.warning(`P${x.page_no} ${x.page_name} 请先选择对应的新画布`)
            return
          }
          mapping[x.page_id] = x._chosen
        }
      }
      const names = chosen.map(x => `P${x.page_no} ${x.page_name}`).join('、')
      try {
        await this.$confirm(
          `将替换 ${chosen.length} 张画布：${names}。\n\n` +
          `只覆盖这些画布的原文/标注/截图；其余画布、任务级全局产物（需求摘要/澄清/用例/冒烟）均不动。\n` +
          `这些画布的旧结构化/澄清/用例产物会保留但已过期，替换后请重跑它们的结构化及后续步骤。`,
          '确认替换画布', { type: 'warning', confirmButtonText: '确认替换', cancelButtonText: '取消' }
        )
      } catch (e) {
        return
      }
      this.compareReplacing = true
      try {
        const res = await request({
          url: `${this.base()}/${this.protoId}/apply-page-replacements/`,
          method: 'post',
          data: { compare_id: this.compareId, page_ids: chosen.map(x => x.page_id), mapping },
        })
        this.compareDialogVisible = false
        this.$message({
          type: 'success', duration: 10000, showClose: true,
          message: res.data.message || '替换完成',
        })
        // 替换后主动清掉图片预览缓存，否则「卡片已换新图、点开详情仍是旧图」
        this.invalidateShotCache()
        this.loadDetail()
      } catch (e) {
        this.$message.error('替换失败：' + (e.response?.data?.detail || e.message))
      } finally {
        this.compareReplacing = false
      }
    },
    /** 删除产品已从原型移除的画布：按 id 精确删，弹窗二次确认（不可逆） */
    async deleteSelectedPages() {
      const chosen = (this.pages || []).filter(p => p.selected)
      if (!chosen.length) {
        this.$message.warning('请先勾选要删除的画布')
        return
      }
      const names = chosen.map(p => `P${p.page_no} ${p.page_name || '未命名画布'}`).join('、')
      try {
        await this.$confirm(
          `确认删除以下 ${chosen.length} 张画布？\n${names}\n\n` +
          `⚠️ 该操作不可逆：画布行、逐页产物（需求摘要/澄清/测试点/用例）以及读取产物中对应条目都会被删除。\n` +
          `其余画布、任务级全局产物（需求摘要/澄清/用例/冒烟/阶段确认）不受影响。\n` +
          `文件夹筛选只影响查看，不影响本次删除范围。`,
          '删除画布（不可逆）',
          { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消',
            confirmButtonClass: 'el-button--danger' }
        )
      } catch (e) {
        return
      }
      this.deletingPages = true
      try {
        const res = await request({
          url: `${this.base()}/${this.protoId}/delete-pages/`,
          method: 'post',
          data: { page_ids: chosen.map(p => p.id) },
        })
        this.$message({ type: 'success', duration: 8000, showClose: true,
          message: res.data.detail || '删除完成' })
        if (this.focused && chosen.some(p => p.id === this.focused.id)) {
          this.drawerVisible = false
          this.focused = null
        }
        this.invalidateShotCache()
        await this.loadDetail()
      } catch (e) {
        this.$message.error('删除失败：' + (e.response?.data?.detail || e.message))
      } finally {
        this.deletingPages = false
      }
    },
    base() {
      // ⚠️ 必须带 `/api` 前缀。后端真实路由是 `path('api/requirement-analysis/', ...)`，
      // 不带 /api 的形态**只有 log-viewer / log-raw 两个别名**，其余接口一律 404。
      //
      // 实测（容器内带鉴权，排除 SPA 兜底干扰）：
      //   /requirement-analysis/api/modao/80/clarify/      -> 404
      //   /api/requirement-analysis/api/modao/80/clarify/  -> 200  ← 正确
      //
      // ⚠️ 别用 `curl` 看不带 /api 的地址来判断"通不通"：nginx 对 GET 会返回
      // SPA 兜底（200 + index.html），看起来是通的，其实是假的。POST 才会露出 404。
      return '/requirement-analysis/api/modao'
    },
    shotUrl(rel) {
      if (!rel) return ''
      // 已经是 http(s)/data 开头（已拼好）就直接返回；否则按相对 MEDIA_ROOT 路径拼接
      if (/^(https?:|data:)/i.test(rel)) return rel
      let path = rel.replace(/^\/+/, '')
      // 后端模型存的是相对 MEDIA_ROOT 的路径（如 modao/<uuid>/page_1.jpg）
      if (!path.startsWith('media/')) path = 'media/' + path
      return '/' + path
    },
    shotPreviewList(p) {
      if (!p) return []
      // ⚠️ 缓存必须和「当前截图」绑定（2026-12-02 修复）：
      // 替换/删除画布后 loadDetail() 用 {...old, ...p} 合并对象，会把旧对象上的
      // _previewList 一起继承下来（后端数据里没有这个前端私有字段，覆盖不掉），
      // 结果卡片缩略图（:src 直接读 screenshot）已是新图，点开放大预览仍是旧图。
      // 用签名校验：screenshot / screenshot_segments 任一变化就立即重算。
      const sig = (p.screenshot || '') + '|' + (p.screenshot_segments || '')
      if (p._previewList && p._previewSig === sig) return p._previewList
      // 优先使用分段截图（超长画布被拆成多段）；否则仅主图
      const segs = this.parseArr(p.screenshot_segments)
      const list = segs.length ? segs.map(s => this.shotUrl(s)) : (p.screenshot ? [this.shotUrl(p.screenshot)] : [])
      p._previewSig = sig
      p._previewList = list
      return list
    },
    /** 替换/删除画布后主动清掉所有预览缓存，避免 el-image 放大图停留在旧截图 */
    invalidateShotCache() {
      ;(this.pages || []).forEach(p => { p._previewList = null; p._previewSig = '' })
      if (this.focused) { this.focused._previewList = null; this.focused._previewSig = '' }
    },
    canvasLabel(p) {
      return (p.parent_name ? (p.parent_name + ' / ') : '') + (p.page_name || ('P' + p.page_no))
    },
    /** 运行时长展示：<60s 显示秒，否则显示分（避免「生成中 420 秒」这种读起来费劲的文案） */
    fmtElapsed(sec) {
      const s = Math.max(0, Number(sec) || 0)
      if (s < 60) return `${Math.round(s)} 秒`
      return `${Math.floor(s / 60)} 分 ${String(Math.round(s % 60)).padStart(2, '0')} 秒`
    },
    /** 提交前拉取后端实时运行状态（不依赖 3 秒轮询），顺带刷新本地的运行中标记 */
    async fetchRunningState() {
      try {
        const res = await request({ url: `${this.base()}/${this.protoId}/running/`, method: 'get' })
        const d = res.data || {}
        this.runningPages = d.running_pages || []
        this.protoRunning = d.proto_running || null
        return d
      } catch (e) {
        return null   // 探测失败不阻塞提交，交给后端 409 兜底
      }
    },
    stageMeta(stage, status) {
      if (status === 'failed') return { label: '失败', type: 'danger' }
      if (status === 'extracting') return { label: '读取中', type: 'warning' }
      if (status === 'needs_rerun') return { label: '需重跑', type: 'warning' }
      const map = {
        0: { label: '待读取', type: 'info' },
        1: { label: '已通读', type: 'success' },
        2: { label: '已澄清', type: 'success' },
        3: { label: '已设计', type: 'success' },
        4: { label: '已生成', type: 'success' },
      }
      return map[stage] || { label: '阶段' + stage, type: 'info' }
    },
    /**
     * 解析「需重跑」的真实原因（2026-11-06）。
     *
     * 后端只在两种情况下写 stage_status=needs_rerun：
     *   ① 画布产物被人工编辑 → rerun_stages 为下游阶段（摘要/澄清变更=[3,4]，测试点变更=[4]）
     *   ② 画布级回退 → rerun_stages 为 [N, N+1, N+2, N+3] 连续四段
     * 这里把阶段号翻译成「因为什么、要重跑哪一步」，避免用户只看到三个字「需重跑」。
     */
    rerunInfo(p) {
      const stages = this.parseArr(p && p.rerun_stages)
        .map(Number).filter(n => n > 0).sort((a, b) => a - b)
      const stageNames = { 1: '读取', 2: '结构化', 3: '澄清', 4: '用例' }
      if (!stages.length) {
        return { reason: '上游产物变更，下游内容基于旧内容，建议重跑', action: 'design', stages }
      }
      // 回退特征：连续四个阶段
      const isRollback = stages.length === 4
        && stages.every((s, i) => i === 0 || s === stages[i - 1] + 1)
      if (isRollback) {
        const from = stages[0]
        return {
          reason: `手动回退到「${stageNames[from] || ('阶段' + from)}」，该画布需重新跑到用例`,
          action: this.actionOfStage(from),
          stages,
        }
      }
      if (stages.includes(3)) {
        return {
          reason: '摘要或澄清已修改，测试点与冒烟基于旧内容，需重跑测试设计',
          action: 'design',
          stages,
        }
      }
      if (stages.includes(4)) {
        return {
          reason: '测试点已修改，冒烟基于旧内容，需重新生成用例/冒烟',
          action: 'generate-cases',
          stages,
        }
      }
      return {
        reason: '上游产物变更，下游内容基于旧内容，建议重跑',
        action: this.actionOfStage(stages[0]),
        stages,
      }
    },
    actionOfStage(stage) {
      return ({ 1: 'struct', 2: 'clarify', 3: 'design', 4: 'generate-cases' })[Number(stage)] || 'design'
    },
    /** 一键重跑「需重跑」画布：按最小失效阶段选对应动作，跑完后端会自动清掉标记 */
    async rerunCanvas(p) {
      const info = this.rerunInfo(p)
      const actionLabel = {
        struct: '结构化', clarify: '澄清', design: '测试设计', 'generate-cases': '生成用例/冒烟',
      }[info.action] || info.action
      try {
        await this.$confirm(
          `将重跑画布「${this.canvasLabel(p)}」的【${actionLabel}】阶段。\n\n` +
          `原因：${info.reason}\n\n` +
          '重跑会按当前最新内容重新生成该阶段产物（覆盖旧结果），是否继续？',
          '重跑确认',
          { type: 'warning', confirmButtonText: '开始重跑', cancelButtonText: '取消' }
        )
      } catch (e) {
        return
      }
      const ok = await this.runCanvasStage(info.action, p)
      if (ok) {
        this.$message.success(`已提交【${actionLabel}】重跑，完成后「需重跑」标记会自动消失`)
      }
    },
    parseArr(s) {
      if (!s) return []
      if (Array.isArray(s)) return s
      try {
        const v = JSON.parse(s)
        if (Array.isArray(v)) return v
        if (v.data && Array.isArray(v.data)) return v.data
        // 冒烟产物为 {smoke_overview, smoke_testcases} 结构，取其用例数组
        if (v.smoke_testcases && Array.isArray(v.smoke_testcases)) return v.smoke_testcases
        return []
      } catch (e) {
        return []
      }
    },
    pretty(s) {
      if (!s) return ''
      try {
        return JSON.stringify(JSON.parse(s), null, 2)
      } catch (e) {
        return s
      }
    },
    async loadDetail() {
      if (this._polling) return
      this._polling = true
      this.loading = true
      try {
        // 性能与防超时修复（2026-11-06）：
        // 轮询一律使用轻量模式（?light=1），仅跟踪画布状态和任务进度（约 112KB / 0.5s）。
        // 绝不反复轮询全量详情（6.8MB），彻底避免网络与 Socket 队列拥塞导致 300000ms 超时。
        // 全量业务产物（用例/测试点/摘要）由 ensureFullDetail() 按需拉取并缓存在内存中。
        const res = await request({ url: `${this.base()}/${this.protoId}/`, method: 'get', params: { light: 1 } })

        // 合并 proto 基础状态字段，保留已有的全量重度字段
        this.proto = {
          ...this.proto,
          ...res.data,
          testcases_json: res.data.testcases_json !== undefined ? res.data.testcases_json : this.proto?.testcases_json,
          final_testpoints_json: res.data.final_testpoints_json !== undefined ? res.data.final_testpoints_json : this.proto?.final_testpoints_json,
          extracted_json: res.data.extracted_json !== undefined ? res.data.extracted_json : this.proto?.extracted_json,
          smoke_json: res.data.smoke_json !== undefined ? res.data.smoke_json : this.proto?.smoke_json,
        }

        // 运行中画布：后端在 detail 里带出进程内锁快照（light/full 都有），
        // 以服务端为准覆盖本地乐观标记，锁释放后自动消失。
        this.runningPages = res.data.running_pages || []
        this.protoRunning = res.data.proto_running || null
        const incoming = (res.data.pages || []).slice().sort((a, b) => (a.page_no || 0) - (b.page_no || 0))
        // 勾选状态以服务端为准（它已持久化），但用户刚点、还没写回完成的改动
        // 不能被轮询结果覆盖 —— 否则会出现"勾了又被弹回去"的抖动。
        const pending = this.pendingSelection
        const oldMap = new Map((this.pages || []).map(x => [x.id, x]))
        this.pages = incoming.map(p => {
          const old = oldMap.get(p.id)
          const targetSelected = (pending && Object.prototype.hasOwnProperty.call(pending, p.id)) ? pending[p.id] : p.selected
          if (old &&
              old.stage_status === p.stage_status &&
              old.current_stage === p.current_stage &&
              old.page_name === p.page_name &&
              old.selected === targetSelected &&
              old.error_message === p.error_message &&
              old.recognition_note === p.recognition_note &&
              old.screenshot === p.screenshot) {
            return old
          }
          return {
            ...old,
            ...p,
            // 保持可能已加载的重度业务产物不被 light 模式覆盖
            page_summary: p.page_summary !== undefined ? p.page_summary : (old ? old.page_summary : undefined),
            page_clarification: p.page_clarification !== undefined ? p.page_clarification : (old ? old.page_clarification : undefined),
            page_testpoints_json: p.page_testpoints_json !== undefined ? p.page_testpoints_json : (old ? old.page_testpoints_json : undefined),
            page_testcases_json: p.page_testcases_json !== undefined ? p.page_testcases_json : (old ? old.page_testcases_json : undefined),
            page_smoke_json: p.page_smoke_json !== undefined ? p.page_smoke_json : (old ? old.page_smoke_json : undefined),
            selected: targetSelected,
          }
        })
        if (this.focused && this.focused.id) {
          // 保持抽屉聚焦对象同步到更新后的新页面对象（保留已有的重字段）
          const fid = this.focused.id
          const found = (this.pages || []).find(x => x.id === fid)
          if (found) this.focused = found
        }
        this.pollFailCount = 0
        if (this.isRunning) this.startPoll()
        // 刷新页面/关掉再回来时恢复"生成中"跟踪：smokeWaiting 是内存状态会丢。
        // 用工作日志判断后台线程是否还在跑（最后一次「开始」晚于最后一次「完成」）。
        if (!this.smokeWaiting) {
          const wl = this.proto.work_log || ''
          const lastStart = wl.lastIndexOf('开始冒烟直通车生成')
          const lastDone = wl.lastIndexOf('冒烟直通车完成')
          if (lastStart >= 0 && lastStart > lastDone) {
            this.smokeWaiting = true
            this._smokeDoneMark = wl.split('冒烟直通车完成').length - 1
            this._smokeWaitStart = Date.now()
            this.startPoll()   // 刷新进来时也能继续跟踪进度
          }
        }
        // 冒烟直通车是后台线程，proto.status 不变；靠 work_log 里的完成标记判断结束，
        // 结束后停止轮询（原逻辑只在 isRunning 时 startPoll、从不 stop，页面会一直刷新）。
        if (this.smokeWaiting) {
          const doneCount = (this.proto.work_log || '').split('冒烟直通车完成').length - 1
          if (doneCount > this._smokeDoneMark) {
            this.smokeWaiting = false
            this.stopPoll()
            this.$message.success('冒烟测试已生成完成')
          } else if (this._smokeWaitStart && Date.now() - this._smokeWaitStart > 30 * 60 * 1000) {
            // 后端线程异常退出时不会写「完成」标记，避免无限轮询
            this.smokeWaiting = false
            this.stopPoll()
            this.$message.warning('冒烟生成超过 30 分钟未完成，已停止自动刷新，请查看工作日志确认后端状态')
          }
        } else if (!this.isRunning) {
          this.stopPoll()
        }
      } catch (e) {
        this.pollFailCount = (this.pollFailCount || 0) + 1
        if (this.pollFailCount >= 5) {
          this.stopPoll()
          this.$message.error('加载失败次数过多已停止轮询：' + (e.response?.data?.detail || e.message))
        } else {
          console.warn('[canvas-board] 轮询刷新失败:', e?.message)
        }
      } finally {
        this.loading = false
        this._polling = false
      }
    },
    /**
     * 按需补拉全量详情（含逐页用例产物）。
     *
     * 首屏走 light 模式省掉 1091KB 的 page_testcases_json / page_summary /
     * page_testpoints_json / page_smoke_json，只有这两处真正需要它们：
     *   ① 切到「用例集合」tab（allCases / allSmoke 要遍历逐页用例）
     *   ② 打开「进入当前阶段」抽屉（focused.page_* 要渲染各阶段产物）
     * 拉过一次就置 _fullLoaded，不重复请求。
     */
    async ensureFullDetail() {
      if (this._fullLoaded || this._fullLoading) return
      this._fullLoading = true
      try {
        const res = await request({ url: `${this.base()}/${this.protoId}/`, method: 'get' })
        this.runningPages = res.data.running_pages || []
        this.protoRunning = res.data.proto_running || null
        const incoming = (res.data.pages || []).slice().sort((a, b) => (a.page_no || 0) - (b.page_no || 0))
        const pending = this.pendingSelection
        const oldMap = new Map((this.pages || []).map(x => [x.id, x]))
        this.pages = incoming.map(p => {
          const old = oldMap.get(p.id) || {}
          return {
            ...old,
            ...p,
            selected: (pending && Object.prototype.hasOwnProperty.call(pending, p.id)) ? pending[p.id] : p.selected,
          }
        })
        // 顶层字段（testcases_json/merged_testcases_json 等）也一并补上，
        // 但保留轻量阶段已有的 proto 结构，避免覆盖掉首屏正在用的字段
        this.proto = { ...this.proto, ...res.data }
        this._fullLoaded = true
        // 抽屉正开着时，把 focused 指向新对象，产物区域才能渲染出来
        if (this.focused) {
          const again = this.pages.find(p => p.id === this.focused.id)
          if (again) this.focused = again
        }
      } catch (e) {
        // 补拉失败不影响首屏查看，用户仍能看到画布卡片
        console.warn('[canvas-board] 补拉全量详情失败:', e?.message)
      } finally {
        this._fullLoading = false
      }
    },
    /**
     * 把勾选结果写回服务端。
     *
     * 为什么要持久化：勾选状态原本只活在当前页面的内存里，
     * 一旦刷新/重新进入，旧的勾选被丢弃、全部回到默认值，
     * 用户每次都要重新取消一遍不需要的画布。
     *
     * 合并写：用 300ms 防抖 + 累积变更集，连点多个画布只发一次请求，
     * 避免逐个点击打出一串请求。
     */
    queueSelectionSave(id, selected) {
      this.pendingSelection[id] = selected
      if (this._selTimer) clearTimeout(this._selTimer)
      this._selTimer = setTimeout(() => this.flushSelectionSave(), 300)
    },
    async flushSelectionSave() {
      this._selTimer = null
      const items = Object.entries(this.pendingSelection)
        .map(([id, selected]) => ({ id: Number(id), selected }))
      if (!items.length) return
      // 先清空待写集合：写入期间的再次点击会进入新的批次
      this.pendingSelection = {}
      try {
        await request({
          url: `${this.base()}/${this.protoId}/update-pages/`,
          method: 'post',
          data: { pages: items },
        })
      } catch (e) {
        this.$message.error('画布勾选状态保存失败：'
          + (e.response?.data?.detail || e.message))
      }
    },
    async openCanvas(p) {
      // 抽屉要渲染 page_summary / page_testpoints_json / page_testcases_json /
      // page_smoke_json 等逐页产物，首屏 light 模式没有这些字段 ⇒ 先补拉全量。
      // 已拉过（_fullLoaded）时 ensureFullDetail 会立即返回，无额外请求。
      this.focused = p
      this.drawerVisible = true
      if (!this._fullLoaded) {
        await this.ensureFullDetail()
      }
    },
    /** 画布产物保存后：刷新列表并保持抽屉停在同一个画布上（loadDetail 会替换 pages 数组） */
    async onArtifactSaved() {
      const id = this.focused && this.focused.id
      await this.loadDetail()
      if (id) {
        const fresh = this.pages.find(x => x.id === id)
        if (fresh) this.focused = fresh
      }
    },
    onGlobalSelectAllChange(val) {
      this.onGlobalSelectAll(val)
    },
    onGlobalSelectAll(selected) {
      const targetPages = this.filteredPages || []
      if (!targetPages.length) return
      for (const p of targetPages) {
        p.selected = selected
        this.pendingSelection[p.id] = selected
      }
      this.flushSelectionSave()
      this.$message.success(selected ? `已全部勾选 ${targetPages.length} 个画布` : '已全部取消勾选')
    },
    onFolderSelectAll(fg) {
      const selected = fg.allSelected
      for (const p of fg.pages) {
        p.selected = selected
        this.queueSelectionSave(p.id, selected)
      }
    },
    onCanvasSelect(p, fg) {
      const selected = fg.pages.filter(x => x.selected).length
      fg.selectedCount = selected
      fg.allSelected = selected === fg.pages.length && fg.pages.length > 0
      fg.indeterminate = selected > 0 && selected < fg.pages.length
      // 单画布勾选也要落库：这是"下次进来记住上次选择"的关键一步
      this.queueSelectionSave(p.id, !!p.selected)
    },
    async onFolderBatchAction(fg, action) {
      const selectedPages = fg.pages.filter(p => p.selected)
      if (!selectedPages.length) {
        this.$message.warning('请先勾选要运行的画布')
        return
      }
      const estimatedTokens = selectedPages.length * 500 * 1.5
      const actionLabels = { 'struct': '需求结构化', 'clarify': '需求澄清', 'design': '测试设计', 'generate-cases': '生成用例' }
      const actionLabel = actionLabels[action] || action

      const missingSummary = selectedPages.filter(p => !(p.page_summary || '').trim()).length
      const summaryWarn = (['design', 'generate-cases'].includes(action) && missingSummary)
        ? `\n\n⚠️ 其中 ${missingSummary} 个画布还没有①结构化摘要，将用「本画布原文+澄清结论」兜底生成（建议先跑结构化，模块拆分更准）。`
        : ''
      try {
        await this.$confirm(
          `将为文件夹「${fg.path || '未分组'}」下的 ${selectedPages.length} 个画布运行【${actionLabel}】，预计消耗 token 约 ${Math.round(estimatedTokens)} 个。${summaryWarn}\n\n是否继续？批量执行将按顺序串行排队。\n可随时点页面顶部「刷新」查看进度。`,
          `${actionLabel} · 批量确认`,
          {
            distinguishCancelAndClose: true,
            confirmButtonText: '继续批量',
            cancelButtonText: '取消',
            type: 'info',
          }
        )
        const ok = await this.runCanvasStage(action, { id: selectedPages.map(p => p.id) })
        // 只有接口真的成功才提示"已提交"，失败时 runCanvasStage 已弹过具体错误
        if (ok) {
          this.$message.success(`已为文件夹「${fg.path || '未分组'}」的 ${selectedPages.length} 个画布提交【${actionLabel}】，请稍候`)
        }
      } catch (err) {
        // 点「取消 / 关闭」确认框 = 什么都不做。
        //
        // ⚠️ 这里曾有两个 bug，都会造成"点了取消反而继续执行"：
        //   1) 形参命名为 action，遮蔽了外层入参 → 传下去的是 'cancel' → 拼出
        //      `.../80/cancel/` → 每台设备 404；
        //   2) 更严重的是**取消了还逐个画布发请求**（原意是想"退化成逐个执行"）——
        //      点「取消」的语义就是中止，绝不能再发任何执行请求。
        //      Element Plus 的 $confirm 在 distinguishCancelAndClose 下
        //      取消会 reject 出字符串 'cancel'，这里必须直接忽略。
        if (err !== 'cancel' && err !== 'close') {
          // 非取消类异常（极少见）才提示，避免静默失败
          this.$message.warning(`批量提交未执行：${err && err.message ? err.message : err}`)
        }
      }
    },
    /** 画布级前置校验：③测试设计/④生成用例依赖①结构化摘要，缺失时给出明确提示 */
    async ensureRequirementReady(page, action) {
      if (!['design', 'generate-cases', 'smoke-direct'].includes(action)) return true
      if (Array.isArray(page.id)) return true            // 批量运行：不逐个确认，直接放行
      if ((page.page_summary || '').trim()) return true  // 已有结构化摘要
      const hasInput = (page.page_clarification || '').trim()
      try {
        await this.$confirm(
          `画布「${this.canvasLabel(page)}」还没有①结构化摘要（page_summary 为空）。\n\n` +
          (hasInput
            ? '继续的话，后端会用「本画布原文 + 已填澄清结论」兜底生成，模块拆分可能不如结构化后准确。'
            : '该画布也没有可用的原文/澄清内容，后端会直接中止生成（避免凭空编造无关用例）。') +
          '\n\n建议先点「🔧 结构化」，再生成测试点。仍要继续吗？',
          '该画布尚未结构化',
          { type: 'warning', confirmButtonText: '仍然继续', cancelButtonText: '先去结构化' }
        )
        return true
      } catch (e) {
        return false
      }
    },
    // ---------- 冒烟清单：逐条删除 / 修改 / 导出到禅道 ----------
    _nowText() {
      const d = new Date()
      const p = n => String(n).padStart(2, '0')
      return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ` +
        `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
    },
    _readSmokeDoc() {
      // 返回完整 doc（保留 smoke_overview）+ 原始用例数组。
      // 只重写 smoke_testcases，其余字段（生成时间、覆盖率、变更点清单）原样保留。
      const doc = JSON.parse((this.proto && this.proto.smoke_json) || '{}')
      const cases = Array.isArray(doc.smoke_testcases) ? doc.smoke_testcases : null
      if (!cases) throw new Error('冒烟产物结构异常，请重新生成后再编辑')
      return { doc, cases }
    },
    _syncSmokeOverview(doc, cases) {
      const ov = doc.smoke_overview || (doc.smoke_overview = {})
      ov.final_count = cases.length
      ov.total_smoke = cases.length
      ov.last_edited_at = this._nowText()
      // 保留的需求点按实际清单重算，避免删完还显示旧的「清单内保留 N 个需求点」
      const vps = [...new Set(cases.map(tc =>
        (tc.testcase || tc).verify_point || tc.verify_point)
        .filter(v => v && v !== 'MAIN_FLOW'))].sort()
      if (ov.requirement_coverage) {
        ov.requirement_coverage.kept_points = vps.length
        ov.requirement_coverage.kept_ids = vps
      }
      return doc
    },
    async _persistSmoke(doc) {
      // 复用已有的通用产物编辑接口：field=smoke_json 在后端 EDITABLE_FIELDS 白名单里。
      // 全程无新增后端接口、无数据库字段变更（零迁移）。
      const value = JSON.stringify(doc)
      await request({
        url: `${this.base()}/${this.protoId}/edit/`,
        method: 'patch',
        data: { field: 'smoke_json', value },
      })
      // 本地同步一份让 computed 立即重算；切到用例集合后 _fullLoaded=true，
      // 后续轮询走全量接口，拉回来的是服务端同一份新值，不会把清单刷掉。
      this.proto.smoke_json = value
    },
    openSmokeEdit(row) {
      if (!this.canEditSmoke) return
      this.smokeEditIndex = row._rawIndex
      this.smokeEditForm = {
        title: row.title || '',
        steps: row.steps || '',
        expected: row.expected || '',
      }
      this.smokeEditVisible = true
    },
    async saveSmokeEdit() {
      const f = this.smokeEditForm
      if (!f.title.trim()) {
        this.$message.warning('用例标题不能为空')
        return
      }
      this.savingSmoke = true
      try {
        const { doc, cases } = this._readSmokeDoc()
        const tc = cases[this.smokeEditIndex]
        if (!tc) throw new Error('定位不到该用例，请刷新页面后重试')
        const target = tc.testcase || tc
        target.title = f.title.trim()
        target.test_steps = f.steps.trim()
        target.pass_criteria = f.expected.trim()
        // 清掉同义旧字段，避免展示时又读回旧值
        delete target.name; delete target.case_name
        delete target.steps; delete target.expected
        if (tc.testcase) {
          tc.title = target.title
          tc.test_steps = target.test_steps
          tc.pass_criteria = target.pass_criteria
        }
        this._syncSmokeOverview(doc, cases)
        await this._persistSmoke(doc)
        this.smokeEditVisible = false
        this.$message.success('已保存修改，冒烟清单已更新')
      } catch (e) {
        this.$message.error('保存失败：' + (e.response?.data?.detail || e.message))
      } finally {
        this.savingSmoke = false
      }
    },
    async deleteSmokeCase(row) {
      if (!this.canEditSmoke) return
      try {
        await this.$confirm(
          `确定删除冒烟用例「${String(row.title || '未命名用例').slice(0, 40)}」吗？` +
          '删除后不可撤销（重新生成冒烟会覆盖整份清单）。',
          '删除冒烟用例',
          { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
        )
      } catch (e) {
        return
      }
      this.savingSmoke = true
      try {
        const { doc, cases } = this._readSmokeDoc()
        const idx = row._rawIndex
        if (idx == null || !cases[idx]) throw new Error('定位不到该用例，请刷新页面后重试')
        cases.splice(idx, 1)
        this._syncSmokeOverview(doc, cases)
        await this._persistSmoke(doc)
        this.$message.success('已删除，冒烟清单已更新')
      } catch (e) {
        this.$message.error('删除失败：' + (e.response?.data?.detail || e.message))
      } finally {
        this.savingSmoke = false
      }
    },
    async exportSmokeZentao() {
      const list = this.filteredSmoke || []
      if (!list.length) {
        this.$message.warning('当前没有可导出的冒烟用例')
        return
      }
      this.exportingSmoke = true
      try {
        // 复用后端 export-smoke-zentao：POST 用例列表 → 禅道导入字段的 CSV。
        // 固定口径：整份冒烟压成 1 条用例（标题=文件名，UTF-8 无 BOM），
        // 不带 BOM 是因为带 BOM 禅道会把首列表头读成 "\ufeff用例标题"、整批判「没有数据」。
        const cases = list.map(r => ({
          title: r.title || '',
          steps: r.steps || '',
          expected: r.expected || '',
          module: r.module || '',
          priority: r.priority || 'P0',
          precondition: r.precondition || '',
          sourceCanvas: r.sourceCanvas || '',
        }))
        const rawTitle = (this.proto && this.proto.title) || (`任务#${this.protoId}`)
        const safeTitle = String(rawTitle).replace(/[\\/:*?"<>|]/g, '_')
        const caseName = `${safeTitle}_冒烟测试`
        const res = await request({
          url: `${this.base()}/${this.protoId}/export-smoke-zentao/`,
          method: 'post',
          data: { cases, format: 'csv', encode: 'utf-8', layout: 'single', case_title: caseName },
          responseType: 'blob',
        })
        const fileName = `${caseName}.csv`
        const url = window.URL.createObjectURL(res.data)
        const a = document.createElement('a')
        a.href = url
        a.download = fileName
        document.body.appendChild(a)
        a.click()
        document.body.removeChild(a)
        window.URL.revokeObjectURL(url)
        this.$message({
          type: 'success', duration: 8000, showClose: true,
          message: `已导出 1 条用例「${caseName}」→ ${fileName}，内含 ${cases.length} 个步骤。` +
            `禅道导入时编码选 UTF-8，并选好所属模块。`,
        })
      } catch (e) {
        this.$message.error('导出失败：' + (e.response?.data?.detail || e.message))
      } finally {
        this.exportingSmoke = false
      }
    },
    async runTaskSmokeDirect() {
      // 任务级冒烟直通车：生成一份全局冒烟清单（≤60 条，不落单画布产物）。
      // 看板上勾了哪些画布，就只对这些画布生成；默认全选 = 整条需求链接。
      if (this.busy) return
      const scope = this.smokeScope
      if (!scope.total) {
        this.$message.warning('尚未读取到画布，请先刷新页面')
        return
      }
      if (!scope.selectedCount) {
        this.$message.warning('当前未勾选任何画布，请先在「画布任务看板」勾选要生成的画布')
        return
      }
      // 注意：看板首屏是 light 模式，不含 page_summary，只能用 current_stage 判断结构化完成度
      const structPages = (this.pages || []).filter(p => p.selected && (p.current_stage || 0) >= 1)
      if (!structPages.length) {
        this.$message.warning('勾选的画布都还没完成结构化，请先运行「🔧 结构化」')
        return
      }
      const scopeDesc = scope.isAll
        ? `本任务全部 ${structPages.length} 个已结构化画布`
        : `勾选的 ${scope.selectedCount} 个画布（其中 ${structPages.length} 个已结构化）`
      const skipTip = (scope.selectedCount > structPages.length)
        ? `\n其中 ${scope.selectedCount - structPages.length} 个画布尚未结构化，本次会被跳过。`
        : ''
      const rangeTip = scope.isAll
        ? ''
        : '\n未勾选的画布不会纳入本次生成（如需全量，请先「全选当前画布」）。'
      try {
        await this.$confirm(
          `将对${scopeDesc}生成一份全局冒烟测试用例` +
          `（整个需求链接共用上限 60 条，跨画布统筹排序，预计需要几分钟）。` +
          skipTip + rangeTip + '\n\n是否继续？',
          '生成冒烟测试',
          { type: 'info', confirmButtonText: '开始生成', cancelButtonText: '取消' }
        )
      } catch (e) {
        return
      }
      this.busy = true
      try {
        // 记录提交前的完成标记数量，用于轮询时判断本次生成是否结束
        this._smokeDoneMark = (this.proto?.work_log || '').split('冒烟直通车完成').length - 1
        await request({
          url: `${this.base()}/${this.protoId}/smoke-direct/`,
          method: 'post',
          // 全选不传 page_ids：后端按任务级默认全量，行为与历史一致。
          // 部分勾选传勾选画布 id：后端按 id 精确定位，同名画布不会被误纳入。
          data: scope.isAll ? {} : { page_ids: scope.ids },
        })
        this.smokeWaiting = true
        this._smokeWaitStart = Date.now()
        // 重新生成期间先把旧清单标记为"过期"，避免用户把旧结果当成新结果
        this.$message.success('已提交，正在后台生成（约 2-5 分钟），完成后会自动提示并刷新列表')
        // 切到「用例集合」页签并补拉全量详情（冒烟产物 smoke_json 轻量模式不返回），
        // 这样生成进度和结果能直接展示，不用用户手动切页签。
        this.activeTab = 'cases'
        this.ensureFullDetail()
        this.startPoll()
      } catch (e) {
        this.$message.error('提交失败：' + (e.response?.data?.detail || e.message))
      } finally {
        this.busy = false
      }
    },
    /**
     * 重跑覆盖预警（2026-12-01）：
     * 后端 modao_design 会算 is_rerun / rerun_page_count / rerun_testpoint_count 并写工作日志，
     * 但前端此前完全没消费这些字段 —— 用户点下去之前看不到"会覆盖多少条已有产物"，
     * 实测 proto 111 在 26 分钟内对同一画布完整跑了两轮（约 82 万 token）。
     */
    async confirmOverwrite(pageIds, action) {
      if (!['design', 'generate-cases'].includes(action)) return true
      const artifactKey = action === 'design' ? 'page_testpoints_json' : 'page_testcases_json'
      const label = action === 'design' ? '测试点' : '测试用例'
      const hits = []
      for (const id of pageIds) {
        const p = this.pages.find(x => x.id === id)
        if (!p) continue
        const n = this.parseArr(p[artifactKey]).length
        if (n > 0) hits.push({ name: this.canvasLabel(p), n })
      }
      if (!hits.length) return true
      const total = hits.reduce((a, b) => a + b.n, 0)
      const who = hits.length === 1 ? `画布「${hits[0].name}」` : `${hits.length} 个画布`
      try {
        await this.$confirm(
          `${who}已有 ${total} 条${label}，本次是「重新生成」而不是「续跑」，会整批覆盖这些内容。\n\n是否继续？`,
          `将覆盖已有${label}`,
          { type: 'warning', confirmButtonText: '继续重跑', cancelButtonText: '取消' }
        )
        return true
      } catch (e) {
        return false
      }
    },
    async runCanvasStage(action, page) {
      if (this.busy) return
      if (!(await this.ensureRequirementReady(page, action))) {
        if (!Array.isArray(page.id)) this.$message.info('已取消：请先运行「🔧 结构化」')
        return
      }
      const pageIds = Array.isArray(page.id) ? page.id : [page.id]
      // 提交前先问后端实时状态：本地 runningMap/protoRunning 来自 3 秒轮询，
      // 滞后窗口内连点仍会重复起线程（proto 100 的主要浪费来源）。
      // 探测失败（网络抖动）不阻塞，交给后端 409 兜底。
      await this.fetchRunningState()
      // 后端已按画布加锁（PAGE_RUNS）：同一画布在跑时再提交会被 409 拒绝。
      // 这里先本地拦一次，给出「已运行 X 分」的可读提示，并允许确认原线程已死后强制重跑。
      const busyIds = pageIds.filter(id => this.runningMap[id] !== undefined)
      let forceRun = false
      if (busyIds.length || this.protoRunning) {
        let tip
        if (this.protoRunning) {
          // 任务级全量运行会遍历所有画布，此时再跑单画布 = 同一批画布重复处理
          tip = `该任务正在全量生成中（已运行 ${this.fmtElapsed(this.protoRunning.elapsed_sec)}），`
            + '全量运行已经覆盖这些画布，单独再跑只会重复消耗模型额度。'
        } else {
          const names = busyIds.map(id => {
            const p = this.pages.find(x => x.id === id)
            return p ? this.canvasLabel(p) : ('#' + id)
          })
          const maxSec = Math.max(...busyIds.map(id => this.runningMap[id] || 0))
          tip = `${names.join('、')} 正在生成中（已运行 ${this.fmtElapsed(maxSec)}）。`
            + '同一画布并行跑多份不会更快，只会重复消耗模型额度、产物互相覆盖。'
        }
        try {
          await this.$confirm(
            tip + '若确认原线程已中断（如容器重启），可选择强制重跑。',
            '画布正在运行',
            { type: 'warning', confirmButtonText: '强制重跑', cancelButtonText: '知道了' }
          )
          forceRun = true
        } catch (e) {
          return false
        }
      }
      // 再确认"会不会覆盖已有产物"：与上面的"正在运行"是两个不同风险，
      // 用户可能确实想重跑，但必须知道这次不是续跑。
      if (!(await this.confirmOverwrite(pageIds, action))) return false
      this.busy = true
      try {
        await request({
          url: `${this.base()}/${this.protoId}/${action}/`,
          method: 'post',
          data: { page_ids: pageIds, force_run: forceRun },
        })
        // 本地乐观标记：轮询要 3 秒后才回填服务端状态，不等的话这 3 秒内用户还能再点一次
        pageIds.forEach(id => {
          if (this.runningMap[id] === undefined) {
            this.runningPages.push({ page_id: id, action, elapsed_sec: 0 })
          }
        })
        if (!Array.isArray(page.id)) {
          const actionLabel = {
            struct: '结构化', clarify: '澄清', design: '测试设计',
            'generate-cases': '生成用例', 'smoke-direct': '生成冒烟测试',
          }[action] || this.stageMeta(page.current_stage, page.stage_status).label
          this.$message.success(`已为画布「${this.canvasLabel(page)}」提交【${actionLabel}】的运行请求`)
        }
        this.startPoll()
        // 返回成功标志：调用方（onFolderBatchAction）据此决定要不要提示"已提交"。
        // 之前这里把异常吞在内部，调用方照样弹"提交成功"，接口其实已经失败 →
        // 同屏出现"提交失败 404"和"提交成功"两条互相矛盾的消息，误导极强。
        return true
      } catch (e) {
        const st = e.response?.status
        const detail = e.response?.data?.detail || e.message
        // 409 = 后端画布锁判定该画布正在运行，文案已含画布名与已运行时长
        this.$message.error((st === 409 ? '未启动：' : '提交失败：') + detail)
        return false
      } finally {
        this.busy = false
      }
    },
    startPoll() {
      this.stopPoll()
      // ⚠️ 2026-11-05（生产事故：MySQL 连接被打满 → 全站 500）：
      // 轮询只在 isRunning 时启用，但 loadDetail() 在 _fullLoaded=true 后会拉**全量**
      // 详情（含逐页用例产物 + 后端 _adopted_entry_keys 全量判重）。
      // 一旦单次请求耗时接近或超过 3 秒，请求就会不断堆积、连接只增不减
      // （实测 152/151，Sleep 150 条但 time>60 仅 1 条 = 高频短命连接）。
      // 改为「上一次请求完成后再排下一次」，避免并发叠加。
      // ⚠️ 必须用世代号（pollGen）：stopPoll 无法取消已 await 中的请求，
      // 组件卸载后 tick 恢复执行时若仍无条件 setTimeout，会重新把轮询挂起来
      // （定时器泄漏 + 卸载后继续打接口）。世代号让旧 tick 直接作废。
      const gen = ++this.pollGen
      const tick = async () => {
        if (gen !== this.pollGen || !this.isRunning) return
        try {
          await this.loadDetail()
        } catch (e) {
          // loadDetail 内部已提示，这里只保证轮询不中断
        }
        if (gen !== this.pollGen || !this.isRunning) return
        this.pollTimer = setTimeout(tick, 3000)
      }
      this.pollTimer = setTimeout(tick, 3000)
    },
    stopPoll() {
      // 递增世代号，使任何在途 tick 的后续 setTimeout 失效
      this.pollGen = (this.pollGen || 0) + 1
      if (this.pollTimer) {
        // startPoll 用的是 setTimeout 链式（避免请求叠加），必须用 clearTimeout
        clearTimeout(this.pollTimer)
        clearInterval(this.pollTimer)
        this.pollTimer = null
      }
    },
    goBack() {
      this.$router.push('/ai-generation/modao-skill')
    },
    goToPipeline() {
      this.$router.push(`/ai-generation/modao-pipeline/${this.protoId}`)
    },
    goToCaseMerge() {
      this.$router.push(`/ai-generation/modao-case-merge/${this.protoId}`)
    },
  },
}
</script>

<style scoped lang="scss">
.canvas-board {
  padding: 16px 20px 40px;
  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 12px;
    .header-left {
      display: flex;
      align-items: center;
      gap: 12px;
      h2 { margin: 0; font-size: 18px; }
    }
    .proto-title { color: #606266; font-size: 13px; }
  }
  .canvas-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
    gap: 14px;
    margin-top: 8px;
  }
  .canvas-card {
    &.is-failed { border-color: #f56c6c; }
    &.is-active { border-color: #e6a23c; }
    &.is-selected { border-color: #409eff; box-shadow: 0 0 0 2px rgba(64,158,255,.2); }
    .card-thumb {
      position: relative;
      display: block;
      width: 100%;
      height: 160px;
      border-radius: 6px;
      overflow: hidden;
      background: #f5f7fa;
      margin-bottom: 10px;
      cursor: zoom-in;
      :deep(img) { width: 100%; height: 100%; object-fit: contain; display: block; background: #fff; }
      .thumb-error {
        display: flex; align-items: center; justify-content: center;
        height: 100%; color: #c0c4cc; font-size: 12px;
      }
      &.thumb-empty {
        display: flex; align-items: center; justify-content: center;
        color: #c0c4cc; font-size: 12px; cursor: default;
      }
    }
    .card-head {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 8px;
    }
    .card-title { display: flex; flex-direction: column; gap: 2px; }
    .page-no { font-size: 11px; color: #909399; }
    .page-name { font-weight: 600; font-size: 14px; }
    .card-progress { margin: 10px 0 6px; }
    .card-meta { font-size: 12px; color: #909399; }
    .card-rerun {
      font-size: 12px;
      line-height: 1.6;
      color: #e6a23c;
      background: #fdf6ec;
      border: 1px solid #faecd8;
      border-radius: 4px;
      padding: 4px 8px;
      margin-top: 6px;
    }
    .card-error { font-size: 12px; color: #f56c6c; margin: 6px 0; }
    .card-actions { display: flex; gap: 8px; margin-top: 8px; }
  }
  .cases-toolbar {
    display: flex;
    align-items: center;
    gap: 16px;
    margin-bottom: 12px;
    .cases-count { color: #606266; font-size: 13px; }
  }
  .smoke-block { margin-top: 18px;
    .smoke-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 8px; }
    h4 { margin: 0; display: flex; align-items: center; flex-wrap: wrap; }
    .smoke-head-actions { flex-shrink: 0; }
    .smoke-meta { font-size: 13px; font-weight: normal; color: #909399; }
    .smoke-time { margin-left: 10px; font-size: 12px; font-weight: normal; color: #b1b3b8; }
    .coverage-tag { margin-left: 10px; font-weight: normal; }
    .coverage-alert { margin-bottom: 8px; }
    .miss-item { font-size: 12px; line-height: 1.7; color: #606266; }
    .vp-tag { margin-left: 6px; }
    .smoke-edit-hint { margin-top: 6px; font-size: 12px; color: #909399; }
  }
  .canvas-detail {
    .detail-actions { display: flex; gap: 8px; flex-wrap: wrap; margin: 12px 0; }
    .detail-steps { margin: 12px 0 18px; }
    .detail-shot {
      margin-bottom: 14px;
      h5 { margin: 6px 0; color: #409eff; }
      .shot-segs { font-size: 12px; color: #909399; margin-top: 4px; }
    }
    .detail-stage { margin-bottom: 14px; &.stage-current { border: 1px solid #409eff; box-shadow: 0 0 8px rgba(64,158,255,.25); }
      .stage-pre { white-space: pre-wrap; word-break: break-word; max-height: 360px; overflow: auto; background: #fafafa; padding: 10px; border-radius: 6px; font-size: 12px; margin: 0; }
      .sub-block { margin-bottom: 12px; h5 { margin: 6px 0; color: #409eff; } }
    }
  }
  .empty-tip { padding: 40px 0; }

  .folder-filter-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 16px;
    margin-bottom: 16px;
    padding: 12px 16px;
    background: #f5f7fa;
    border-radius: 8px;
    .filter-controls {
      display: flex;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }
    .folder-count { color: #606266; font-size: 13px; }
  }

  .folder-groups {
    display: flex;
    flex-direction: column;
    gap: 20px;
  }
  .folder-group {
    border: 1px solid #e4e7ed;
    border-radius: 8px;
    padding: 16px;
    background: #fff;
  }
  .folder-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 12px;
    padding-bottom: 12px;
    border-bottom: 1px solid #ebeef5;
    .folder-title {
      font-size: 14px;
      font-weight: 600;
      color: #303133;
    }
    .folder-actions {
      display: flex;
      gap: 8px;
      align-items: center;
      // Element Plus 会给相邻按钮加 margin-left，与 gap 叠加会把这一行撑破，
      // 导致后面的按钮换行/被裁掉。这里清零，只保留 gap。
      :deep(.el-button + .el-button) {
        margin-left: 0;
      }
    }
    // 「本次将执行 N 个画布」的说明文字：把执行范围写在按钮旁边，
    // 避免用户误以为"点这一块 = 执行这一块画布"。
    .action-scope {
      font-size: 12px;
      color: #606266;
      margin-right: 4px;
      &--muted {
        color: #c0c4cc;
      }
    }
  }
}
</style>
