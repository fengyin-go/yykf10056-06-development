<template>
  <section class="sampling-panel" data-testid="sampling-panel">
    <header class="sampling-head">
      <div>
        <h3>抽样交割与实验室待办</h3>
        <p class="page-desc">
          样袋编号关联植保施药记录；实收以样品受理凭证为准，同一实物只入账一次。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn small" data-testid="sampling-refresh" type="button" @click="reload">
          刷新
        </button>
        <button class="btn small" data-testid="sampling-export" type="button" @click="exportCurrent">
          导出抽样交割文件
        </button>
        <button class="btn small" data-testid="sampling-template" type="button" @click="downloadTemplate">
          下载导入模板
        </button>
      </div>
    </header>

    <div class="sampling-grid">
      <div class="sampling-block">
        <h4>样袋</h4>
        <ul class="bag-list">
          <li v-for="bag in bags" :key="String(bag.样袋编号)">
            <button
              class="link"
              type="button"
              :data-testid="`sampling-bag-${bag.样袋编号}`"
              @click="selectBag(String(bag.样袋编号))"
            >
              {{ bag.样袋编号 }}
            </button>
            <span class="tag">{{ bag.实收 ? '已实收' : '未实收' }}</span>
            <span class="tag muted">{{ bagItems(bag) }}</span>
          </li>
          <li v-if="!bags.length" class="muted">暂无样袋，请先导入抽样交割文件。</li>
        </ul>
      </div>

      <div class="sampling-block">
        <h4>导入修订文件</h4>
        <label class="sampling-field">
          <span>抽样交割 CSV</span>
          <input data-testid="sampling-file" type="file" accept=".csv,text/csv" @change="onFile" />
        </label>
        <label class="sampling-field">
          <span>续办人（追加项目由谁续办）</span>
          <input v-model="continueOwner" data-testid="sampling-owner" placeholder="例如：另一岗" />
        </label>
        <label class="sampling-field">
          <span>修订原因</span>
          <input v-model="importRemark" data-testid="sampling-remark" placeholder="例如：更正药剂批号并送乙样" />
        </label>
        <div class="page-actions">
          <button
            class="btn primary small"
            data-testid="sampling-import"
            type="button"
            :disabled="importing || !fileContent"
            @click="importFile"
          >
            {{ importing ? '提交中…' : '提交导入' }}
          </button>
          <span v-if="importNotice" class="sampling-note" data-testid="sampling-import-notice">
            {{ importNotice }}
          </span>
        </div>
      </div>
    </div>

    <div v-if="selected" class="sampling-detail" data-testid="sampling-detail">
      <h4>样袋 {{ selected.样袋编号 }}</h4>
      <dl class="sampling-summary">
        <div>
          <dt>实收凭证</dt>
          <dd data-testid="sampling-receipt">
            {{ selected.实收 ? selected.实收.凭证编号 : '未实收' }}
          </dd>
        </div>
        <div>
          <dt>实收入账次数</dt>
          <dd data-testid="sampling-receipt-count">{{ selected.入账次数 }}</dd>
        </div>
        <div>
          <dt>原施药田块</dt>
          <dd data-testid="sampling-field">{{ selected.原施药田块 || '—' }}</dd>
        </div>
        <div>
          <dt>施药记录</dt>
          <dd>{{ selected.施药记录 ? selected.施药记录.药剂名称 : '—' }}</dd>
        </div>
      </dl>

      <table class="data-table">
        <thead>
          <tr>
            <th>检测项目</th>
            <th>状态</th>
            <th>决定</th>
            <th>药剂批号</th>
            <th>标签</th>
            <th>续办人</th>
            <th>可执行</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="todo in selected.待办" :key="Number(todo.id)" :data-testid="`todo-${todo.id}`">
            <td>{{ todo.检测项目 }}</td>
            <td data-testid="todo-status">{{ todo.状态 }}</td>
            <td>{{ todo.决定 || '—' }}</td>
            <td>{{ todo.药剂批号 || '—' }}</td>
            <td>{{ todo.标签状态 || '—' }}</td>
            <td>{{ todo.续办人 || '—' }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`todo-start-${todo.id}`" @click="start(todo)">
                开始检测
              </button>
              <button class="link" type="button" :data-testid="`todo-report-${todo.id}`" @click="report(todo)">
                出报告
              </button>
              <button class="link" type="button" :data-testid="`todo-invalidate-${todo.id}`" @click="invalidate(todo)">
                标注失效
              </button>
            </td>
          </tr>
          <tr v-if="!selected.待办.length">
            <td colspan="7" class="empty-state">该样袋暂无检测待办</td>
          </tr>
        </tbody>
      </table>

      <div v-if="blockedReasons.length" class="sampling-blocked" data-testid="sampling-blocked">
        <strong>阻碍开测：</strong>
        <span v-for="reason in blockedReasons" :key="reason" class="tag warn">{{ reason }}</span>
      </div>

      <div class="sampling-grid">
        <div class="sampling-block">
          <h4>受理凭证与实收</h4>
          <table class="data-table">
            <thead>
              <tr><th>凭证编号</th><th>时间</th><th>经办人</th><th>入账</th></tr>
            </thead>
            <tbody>
              <tr v-for="(receipt, index) in selected.凭证" :key="index">
                <td>{{ receipt.凭证编号 }}</td>
                <td>{{ receipt.接收时间 }}</td>
                <td>{{ (receipt.行[0] || {}).经办人 }}</td>
                <td>{{ (receipt.行[0] || {}).入账 ? '首次入账' : '仅记经手' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="sampling-block">
          <h4>实际经手情况</h4>
          <ol class="sampling-events">
            <li v-for="event in selected.经手" :key="Number(event.id)">
              <span class="tag">{{ event.类别 }}</span>
              {{ event.说明 }}
              <em class="muted">{{ event.经办人 }} · {{ event.时间 }}</em>
            </li>
          </ol>
        </div>
      </div>

      <div class="sampling-block">
        <h4>补标签并沿原行继续</h4>
        <input v-model="labelValue" data-testid="sampling-label" placeholder="例如：已贴标" />
        <button class="btn small" data-testid="sampling-label-submit" type="button" @click="saveLabel">
          保存标签
        </button>
      </div>

      <div class="sampling-block">
        <h4>登记样品受理凭证</h4>
        <div class="sampling-grid">
          <label class="sampling-field">
            <span>凭证编号</span>
            <input v-model="receiptNo" data-testid="receipt-no" placeholder="例如：RC-2026-0002" />
          </label>
          <label class="sampling-field">
            <span>样袋编号</span>
            <input v-model="receiptBag" data-testid="receipt-bag" :placeholder="selected.样袋编号" />
          </label>
          <label class="sampling-field">
            <span>检测项目（顿号分隔）</span>
            <input v-model="receiptItems" data-testid="receipt-items" placeholder="例如：R、S" />
          </label>
          <label class="sampling-field">
            <span>原施药田块</span>
            <input v-model="receiptField" data-testid="receipt-field" :placeholder="selected.原施药田块" />
          </label>
          <label class="sampling-field">
            <span>标签状态</span>
            <input v-model="receiptLabel" data-testid="receipt-label" placeholder="已贴标 / 缺标签" />
          </label>
          <label class="sampling-field">
            <span>药剂批号</span>
            <input v-model="receiptBatch" data-testid="receipt-batch" placeholder="随修订文件更正时填写" />
          </label>
        </div>
        <button class="btn primary small" data-testid="receipt-submit" type="button" @click="acceptReceipt">
          登记受理凭证
        </button>
      </div>
    </div>

    <p v-if="errorMessage" class="error-text" data-testid="sampling-error">{{ errorMessage }}</p>
    <p v-if="notice" class="sampling-note" data-testid="sampling-notice">{{ notice }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import {
  acceptSampleReceipt,
  downloadSamplingHandover,
  getSamplingBag,
  importSamplingHandover,
  listLabTodos,
  listSamplingBags,
  reportLabTodo,
  startLabTodo,
  invalidateLabTodo,
  updateSampleLabel,
} from '@/api/backend-service'
import type { SamplingBagView, SamplingTodo } from '@/api/backend-service'
import { request } from '@/api/client'

const props = defineProps<{ moduleKey: string; row: Record<string, unknown> | null }>()

const bags = ref<Array<Record<string, unknown>>>([])
const selected = ref<SamplingBagView | null>(null)
const errorMessage = ref('')
const notice = ref('')
const importNotice = ref('')
const fileContent = ref('')
const importing = ref(false)
const continueOwner = ref('')
const importRemark = ref('')
const labelValue = ref('')
const receiptNo = ref('')
const receiptBag = ref('')
const receiptItems = ref('')
const receiptField = ref('')
const receiptLabel = ref('')
const receiptBatch = ref('')

const currentBag = computed(() => {
  const explicit = props.row?.样袋编号
  if (explicit) return String(explicit)
  const first = bags.value[0]?.样袋编号
  return first ? String(first) : ''
})

const blockedReasons = computed(() => {
  const reasons = new Set<string>()
  for (const todo of selected.value?.待办 ?? []) {
    for (const reason of (todo.阻塞原因 as string[] | undefined) ?? []) reasons.add(String(reason))
  }
  return [...reasons]
})

function bagItems(bag: Record<string, unknown>): string {
  const items = bag.检测项目
  return Array.isArray(items) ? items.join('、') : ''
}

function onFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) {
    fileContent.value = ''
    return
  }
  const reader = new FileReader()
  reader.onload = () => {
    fileContent.value = String(reader.result ?? '')
    importNotice.value = `已读取 ${file.name}`
  }
  reader.onerror = () => {
    errorMessage.value = '文件读取失败'
  }
  reader.readAsText(file, 'utf-8')
}

async function reload() {
  errorMessage.value = ''
  try {
    const [bagPayload, todos] = await Promise.all([
      listSamplingBags(),
      listLabTodos({ effective_only: false }),
    ])
    bags.value = bagPayload.items
    void todos
    if (currentBag.value) await selectBag(currentBag.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '抽样数据读取失败'
  }
}

async function selectBag(bag: string) {
  errorMessage.value = ''
  try {
    selected.value = await getSamplingBag(bag)
    labelValue.value = String(selected.value.待办[0]?.标签状态 ?? '')
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '样袋读取失败'
  }
}

async function importFile() {
  importing.value = true
  errorMessage.value = ''
  importNotice.value = ''
  try {
    const result = await importSamplingHandover({
      content: fileContent.value,
      actor: '检验员',
      remark: importRemark.value || undefined,
      continue_owner: continueOwner.value || undefined,
    })
    importNotice.value = String(result.message ?? '导入完成')
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导入失败'
  } finally {
    importing.value = false
  }
}

async function exportCurrent() {
  errorMessage.value = ''
  try {
    const pesticideId = Number(props.row?.id)
    await downloadSamplingHandover(
      props.moduleKey === 'pesticide' && Number.isFinite(pesticideId)
        ? { pesticide_id: pesticideId }
        : currentBag.value
          ? { bag: currentBag.value }
          : {},
    )
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

async function downloadTemplate() {
  errorMessage.value = ''
  try {
    const response = await request('/api/sampling/handover/template')
    if (!response.ok) throw new Error('模板下载失败')
    const url = URL.createObjectURL(await response.blob())
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = 'sampling-handover-template.csv'
    document.body.appendChild(anchor)
    anchor.click()
    document.body.removeChild(anchor)
    URL.revokeObjectURL(url)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '模板下载失败'
  }
}

async function start(todo: SamplingTodo) {
  errorMessage.value = ''
  try {
    const result = await startLabTodo(Number(todo.id), '检测员')
    notice.value = String(result.message)
    if (selected.value) await selectBag(selected.value.样袋编号)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '开测失败'
  }
}

async function report(todo: SamplingTodo) {
  errorMessage.value = ''
  try {
    const result = await reportLabTodo(Number(todo.id), {
      药剂批号: String(todo.药剂批号 ?? selected.value?.施药记录?.药剂批号 ?? ''),
      检测项目: String(todo.检测项目 ?? ''),
    })
    notice.value = String(result.message)
    if (selected.value) await selectBag(selected.value.样袋编号)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '出具报告失败'
  }
}

async function invalidate(todo: SamplingTodo) {
  errorMessage.value = ''
  try {
    const result = await invalidateLabTodo(Number(todo.id), '台账复核不通过')
    notice.value = String(result.message)
    if (selected.value) await selectBag(selected.value.样袋编号)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '标注失效失败'
  }
}

async function saveLabel() {
  if (!selected.value) return
  errorMessage.value = ''
  try {
    const result = await updateSampleLabel(selected.value.样袋编号, labelValue.value, '收样员')
    notice.value = String(result.message)
    await selectBag(selected.value.样袋编号)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '标签更新失败'
  }
}

async function acceptReceipt() {
  if (!selected.value) return
  errorMessage.value = ''
  try {
    const result = await acceptSampleReceipt({
      凭证编号: receiptNo.value,
      行: [{
        样袋编号: receiptBag.value || selected.value.样袋编号,
        样别: selected.value.实收?.样别 ?? '甲样',
        检测项目: receiptItems.value,
        施药田块: receiptField.value || selected.value.原施药田块,
        标签状态: receiptLabel.value,
        药剂批号: receiptBatch.value,
        经办人: '收样员',
      }],
    })
    notice.value = String(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '受理凭证登记失败'
  }
}

watch(() => props.row, () => {
  if (currentBag.value) void selectBag(currentBag.value)
})

onMounted(reload)
</script>
