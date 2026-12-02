# -*- coding: utf-8 -*-
"""
画布局部比对 / 替换 回归测试（2026-12-02）

锁定的不变量：
1. 比对阶段纯读、零模型调用（不写任何业务表、不传视觉/融合配置、绕开 checkpoint）；
2. 按 page_id 精确定位 —— 同名画布只换指定那张，其余行一个字段都不动；
3. 任务级全局产物（requirement_summary / clarification_log / testcases_json /
   smoke_json / stage_confirmations）永远不清空；
4. extracted_json.pages 按 (page_no, page_name) 二元组精确替换；
5. 目标行只把 current_stage 归零，绝不写 needs_rerun（否则后续阶段聚合范围会被
   _selected_page_names() 错误收敛成「只有这几张」，全局摘要会少掉其余画布）。

用 SimpleTestCase + 假对象，不依赖数据库、不碰共享库。
"""
import json
import os
import tempfile
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.requirement_analysis import modao_workflow as mw


# ---------------------------------------------------------------------------
# 假对象：精确记录 save(update_fields=...) 到底更新了哪些字段
# ---------------------------------------------------------------------------
class _FakePage:
    def __init__(self, **kw):
        self.id = kw['id']
        self.page_no = kw['page_no']
        self.page_name = kw['page_name']
        self.text = kw.get('text', '旧原文')
        self.annotations = kw.get('annotations', '[]')
        self.screenshot = kw.get('screenshot', 'old.png')
        self.screenshot_segments = kw.get('screenshot_segments', '[]')
        self.page_summary = kw.get('page_summary', '旧结构化摘要')
        self.page_clarification = kw.get('page_clarification', '人工填的澄清结论')
        self.page_testpoints_json = kw.get('page_testpoints_json', '[{"t": 1}]')
        self.page_testcases_json = kw.get('page_testcases_json', '[{"c": 1}]')
        self.page_smoke_json = kw.get('page_smoke_json', '{}')
        self.current_stage = kw.get('current_stage', 3)
        self.stage_status = kw.get('stage_status', 'done')
        self.rerun_stages = kw.get('rerun_stages', '[]')
        self.error_message = kw.get('error_message', '')
        self.recognition_note = kw.get('recognition_note', '旧备注')
        self.work_log = kw.get('work_log', '')
        self.saved_fields = None

    def save(self, update_fields=None):
        self.saved_fields = list(update_fields or [])

    def delete(self):
        # 供 delete_pages_for_proto 用：从所属管理器里移除自己
        mgr = getattr(self, '_manager', None)
        if mgr is not None and self in mgr._pages:
            mgr._pages.remove(self)
        self.deleted = True

    def snapshot(self):
        return {k: getattr(self, k) for k in (
            'text', 'annotations', 'screenshot', 'screenshot_segments',
            'page_summary', 'page_clarification', 'page_testpoints_json',
            'page_testcases_json', 'page_smoke_json', 'current_stage',
            'stage_status', 'rerun_stages', 'recognition_note')}


class _FakeQS:
    def __init__(self, items):
        self._items = list(items)

    def __iter__(self):
        return iter(self._items)

    def first(self):
        return self._items[0] if self._items else None


class _FakePages:
    def __init__(self, pages):
        self._pages = list(pages)
        for p in self._pages:
            p._manager = self

    def all(self):
        return self

    def count(self):
        return len(self._pages)

    def order_by(self, *args):
        return sorted(self._pages, key=lambda p: p.page_no)

    def filter(self, **kw):
        result = self._pages
        if 'id' in kw:
            result = [p for p in result if p.id == kw['id']]
        if 'id__in' in kw:
            ids = set(kw['id__in'])
            result = [p for p in result if p.id in ids]
        return _FakeQS(result)


class _FakeProto:
    def __init__(self, pages, extracted_json):
        self.id = 138
        self.pk = 138
        self.uuid = 'testuuid123456'
        self.url = 'https://modao.cc/proto/test/sharing?view_mode=read_only'
        self.source_type = 'modao'
        self.extracted_json = extracted_json
        self.work_log = '既有日志\n'
        self.requirement_summary = '全局摘要-旧'
        self.clarification_log = '全局澄清-旧'
        self.testcases_json = '全局用例-旧'
        self.smoke_json = '全局冒烟-旧'
        self.stage_confirmations = '{"stage2_confirmed": true}'
        self.status = 'done'
        self.current_stage = 3
        self.pages = _FakePages(pages)
        self.saved_fields = None

    def save(self, update_fields=None):
        self.saved_fields = list(update_fields or [])


def _extracted(pages=None):
    return json.dumps({
        'urls': ['https://modao.cc/proto/test/sharing?view_mode=read_only'],
        'pages': pages if pages is not None else [
            {'page_no': 9, 'page_name': '教程说明', 'item_cid': 'CID-P9',
             'text': '旧P9', 'screenshot_sha256': 'a' * 64,
             'screenshot': 'old_p9.png', 'annotations': []},
            {'page_no': 12, 'page_name': '教程说明', 'item_cid': 'CID-P12',
             'text': '旧P12', 'screenshot_sha256': 'b' * 64,
             'screenshot': 'old_p12.png', 'annotations': []},
            {'page_no': 13, 'page_name': '器械识别页', 'item_cid': 'CID-P13',
             'text': '旧P13', 'screenshot_sha256': 'c' * 64,
             'screenshot': 'old_p13.png', 'annotations': []},
        ],
        'fused_requirements': [{'source_pages': ['教程说明'], 'requirement': '旧融合需求'}],
        'generation_meta': {'run_at': '2026-12-02 11:15:49'},
    }, ensure_ascii=False)


def _fake_new_pages():
    return [
        {'page_no': 9, 'page_name': '教程说明', 'item_cid': 'CID-P9',
         'text': '旧P9', 'dom_text': '旧P9', 'annotations': [],
         'screenshot': 'new_p9.png', 'screenshot_sha256': 'a' * 64},
        {'page_no': 12, 'page_name': '教程说明', 'item_cid': 'CID-P12',
         'text': '新P12内容', 'dom_text': '新P12内容', 'annotations': [{'n': '改了'}],
         'screenshot': 'new_p12.png', 'screenshot_sha256': 'd' * 64},
        {'page_no': 13, 'page_name': '器械识别页', 'item_cid': 'CID-P13',
         'text': '新P13内容', 'dom_text': '新P13内容', 'annotations': [],
         'screenshot': 'new_p13.png', 'screenshot_sha256': 'e' * 64},
    ]


class _FakeExtractor:
    init_kwargs = []
    sync_kwargs = []
    result = {'pages': [], 'warnings': []}

    def __init__(self, *args, **kwargs):
        _FakeExtractor.init_kwargs.append(kwargs)

    def extract_sync(self, **kwargs):
        _FakeExtractor.sync_kwargs.append(kwargs)
        return _FakeExtractor.result


def _make_proto():
    pages = [
        _FakePage(id=1, page_no=9, page_name='教程说明'),
        _FakePage(id=2, page_no=12, page_name='教程说明'),
        _FakePage(id=3, page_no=13, page_name='器械识别页'),
    ]
    return _FakeProto(pages, _extracted()), pages


# ---------------------------------------------------------------------------
# 纯函数：对齐与变化判定
# ---------------------------------------------------------------------------
class ComparePureFunctionTests(SimpleTestCase):
    def test_item_cid_wins_over_same_name_pages(self):
        """同名画布（P9/P12「教程说明」）靠 item_cid 精确定位，绝不按名字挑第一张。"""
        old = {'page_no': 12, 'page_name': '教程说明', 'item_cid': 'CID-P12'}
        new = [
            {'page_no': 9, 'page_name': '教程说明', 'item_cid': 'CID-P9'},
            {'page_no': 12, 'page_name': '教程说明', 'item_cid': 'CID-P12'},
        ]
        hit, by, cands = mw.cmp_match_new_page(old, new)
        self.assertEqual(by, 'item_cid')
        self.assertEqual(hit['page_no'], 12)
        self.assertEqual(cands, [])

    def test_ambiguous_when_same_name_and_cid_all_changed(self):
        """产品删了重建画布导致 cid 全变、页码也变、又有多张同名 → 必须交人工选，不能瞎猜。"""
        old = {'page_no': 12, 'page_name': '教程说明', 'item_cid': 'CID-OLD'}
        new = [
            {'page_no': 20, 'page_name': '教程说明', 'item_cid': 'CID-N1'},
            {'page_no': 21, 'page_name': '教程说明', 'item_cid': 'CID-N2'},
        ]
        hit, by, cands = mw.cmp_match_new_page(old, new)
        self.assertIsNone(hit)
        self.assertEqual(by, 'ambiguous')
        self.assertEqual(len(cands), 2)

    def test_cid_changed_but_page_no_stable_uses_page_no_name(self):
        """cid 全变但页码稳定的两张同名画布：「页码+名称」是可靠兜底，不误判为 ambiguous。"""
        old = {'page_no': 12, 'page_name': '教程说明', 'item_cid': 'CID-OLD'}
        new = [
            {'page_no': 9, 'page_name': '教程说明', 'item_cid': 'CID-N1'},
            {'page_no': 12, 'page_name': '教程说明', 'item_cid': 'CID-N2'},
        ]
        hit, by, _ = mw.cmp_match_new_page(old, new)
        self.assertEqual(by, 'page_no_name')
        self.assertEqual(hit['page_no'], 12)

    def test_page_no_name_fallback(self):
        old = {'page_no': 13, 'page_name': '器械识别页', 'item_cid': ''}
        new = [{'page_no': 13, 'page_name': '器械识别页', 'item_cid': 'X'}]
        hit, by, _ = mw.cmp_match_new_page(old, new)
        self.assertEqual(by, 'page_no_name')
        self.assertEqual(hit['page_no'], 13)

    def test_screenshot_sha_is_the_primary_judge(self):
        info = mw.cmp_change_info(
            {'text': '同', 'screenshot_sha256': 'a' * 64},
            {'text': '同', 'screenshot_sha256': 'b' * 64})
        self.assertTrue(info['changed'])
        self.assertEqual(info['basis'], 'screenshot_sha256')
        self.assertFalse(info['text_changed'])

    def test_text_only_change_does_not_trigger_replace(self):
        """截图哈希一致时，纯文本波动（OCR/视觉模型抖动）不能当作变化依据。"""
        info = mw.cmp_change_info(
            {'text': '旧文案', 'screenshot_sha256': 'a' * 64},
            {'text': '新文案', 'screenshot_sha256': 'a' * 64})
        self.assertFalse(info['changed'])
        self.assertTrue(info['text_changed'])
        self.assertEqual(info['basis'], 'screenshot_sha256')

    def test_missing_sha_falls_back_to_text_fingerprint(self):
        info = mw.cmp_change_info(
            {'text': '旧', 'screenshot_sha256': ''},
            {'text': '新', 'screenshot_sha256': ''})
        self.assertTrue(info['changed'])
        self.assertEqual(info['basis'], 'text_fallback')

    def test_path_prefixed_pseudo_sha_is_not_trusted(self):
        """_mark_duplicate_screenshots 在文件不可读时写 'path:' 伪摘要，不能当真实哈希。"""
        info = mw.cmp_change_info(
            {'text': '旧', 'screenshot_sha256': 'path:abc'},
            {'text': '新', 'screenshot_sha256': 'path:def'})
        self.assertIsNone(info['shot_changed'])
        self.assertEqual(info['basis'], 'text_fallback')

    def test_status_id_validation_blocks_path_traversal(self):
        self.assertTrue(mw._cmp_safe_id('a' * 12))
        self.assertFalse(mw._cmp_safe_id('../../etc/passwd'))
        self.assertFalse(mw._cmp_safe_id('ABCDEF123456'))


# ---------------------------------------------------------------------------
# 比对阶段：纯读 + 零模型调用 + 绕开 checkpoint
# ---------------------------------------------------------------------------
class CompareReadOnlyTests(SimpleTestCase):
    def setUp(self):
        _FakeExtractor.init_kwargs = []
        _FakeExtractor.sync_kwargs = []
        _FakeExtractor.result = {'pages': _fake_new_pages(), 'warnings': []}

    def test_compare_is_read_only_and_zero_model_calls(self):
        proto, pages = _make_proto()
        before_json = proto.extracted_json
        before_snaps = [p.snapshot() for p in pages]

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mw, 'MEDIA_ROOT', tmp), \
             patch('apps.requirement_analysis.modao_extractor.ModaoExtractor', _FakeExtractor):
            payload = mw.compare_pages_for_proto(proto, [2, 3], 'abc123abc123')
            # ⑤ 结果落在 media 卷状态文件（不是数据库）——必须在临时目录销毁前读
            status = mw.read_compare_status(proto.uuid, 'abc123abc123')
            self.assertEqual(status['proto_id'], 138)
            self.assertEqual(len(status['new_pages']), 3)

        # ① 一行库都没写
        self.assertIsNone(proto.saved_fields)
        self.assertEqual(proto.extracted_json, before_json)
        for p, snap in zip(pages, before_snaps):
            self.assertIsNone(p.saved_fields)
            self.assertEqual(p.snapshot(), snap)

        # ② 零模型调用：不传视觉/OCR/融合配置
        self.assertEqual(len(_FakeExtractor.sync_kwargs), 1)
        kw = _FakeExtractor.sync_kwargs[0]
        self.assertIsNone(kw.get('vision_config'))
        self.assertIsNone(kw.get('ocr_vision_config'))
        self.assertIsNone(kw.get('fusion_config'))
        self.assertFalse(kw.get('dual_fusion'))
        self.assertNotIn('target_page_names', kw)

        # ③ 独立 run_id ⇒ 独立 shot_dir + 独立 checkpoint，天然绕开 done_cids 缓存
        self.assertTrue(_FakeExtractor.init_kwargs[0]['run_id'].endswith('__cmp_abc123abc123'))

        # ④ 只返回勾选的 2 张，且都判定为有变化
        self.assertEqual(payload['status'], 'done')
        self.assertTrue(payload['zero_model_calls'])
        self.assertEqual([i['page_id'] for i in payload['items']], [2, 3])
        self.assertTrue(all(i['changed'] for i in payload['items']))
        self.assertTrue(all(i['matched_by'] == 'item_cid' for i in payload['items']))

    def test_unchanged_page_is_reported_as_no_change(self):
        proto, _ = _make_proto()
        new = _fake_new_pages()
        # 让 P12 的截图哈希与旧基线一致 → 只有文本变了，不应判为有变化
        new[1]['screenshot_sha256'] = 'b' * 64
        _FakeExtractor.result = {'pages': new, 'warnings': []}
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mw, 'MEDIA_ROOT', tmp), \
             patch('apps.requirement_analysis.modao_extractor.ModaoExtractor', _FakeExtractor):
            payload = mw.compare_pages_for_proto(proto, [2], 'def456def456')
        self.assertFalse(payload['items'][0]['changed'])
        self.assertTrue(payload['items'][0]['text_changed'])

    def test_spa_render_failure_marks_result_unreliable(self):
        """链接需登录时 SPA 不渲染、截图可能是空白页 → 必须标 unreliable，前端不自动勾选。"""
        proto, _ = _make_proto()
        _FakeExtractor.result = {
            'pages': _fake_new_pages(),
            'warnings': ['原型页面 SPA 未正常渲染（body 仅 0 字），可能需登录/密码或链接已失效'],
        }
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mw, 'MEDIA_ROOT', tmp), \
             patch('apps.requirement_analysis.modao_extractor.ModaoExtractor', _FakeExtractor):
            payload = mw.compare_pages_for_proto(proto, [2], 'aaaabbbbcccc')
        self.assertTrue(payload['unreliable'])
        self.assertTrue(any('SPA' in w for w in payload['warnings']))

    def test_short_read_is_flagged_with_page_counts(self):
        """新读取页数少于库中记录时，必须给出明确告警并带上页数，便于用户核对。"""
        proto, _ = _make_proto()
        _FakeExtractor.result = {'pages': _fake_new_pages()[:2], 'warnings': []}
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mw, 'MEDIA_ROOT', tmp), \
             patch('apps.requirement_analysis.modao_extractor.ModaoExtractor', _FakeExtractor):
            payload = mw.compare_pages_for_proto(proto, [2], 'ddddeeeeffff')
        self.assertTrue(payload['unreliable'])
        self.assertEqual(payload['new_page_count'], 2)
        self.assertEqual(payload['db_page_count'], 3)
        self.assertTrue(any('少于库中已记录' in w for w in payload['warnings']))


# ---------------------------------------------------------------------------
# 替换阶段：按 id 精确替换，其余一切不动
# ---------------------------------------------------------------------------
class ApplyReplacementTests(SimpleTestCase):
    def _payload(self):
        return {
            'proto_id': 138,
            'items': [
                {'page_id': 2, 'page_no': 12, 'page_name': '教程说明',
                 'changed': True, 'basis': 'screenshot_sha256', 'new_page_no': 12},
                {'page_id': 3, 'page_no': 13, 'page_name': '器械识别页',
                 'changed': True, 'basis': 'screenshot_sha256', 'new_page_no': 13},
            ],
            'new_pages': _fake_new_pages(),
        }

    def test_only_selected_id_is_replaced_among_same_name_pages(self):
        """P9 / P12 都叫「教程说明」，只替换 id=2 的 P12，P9 与 P13 一个字段都不动。"""
        proto, pages = _make_proto()
        p9, p12, p13 = pages
        before_p9, before_p13 = p9.snapshot(), p13.snapshot()

        result = mw.apply_replacements_for_proto(proto, self._payload(), [2])

        self.assertEqual(result['updated'], 1)
        self.assertEqual(result['page_ids'], [2])
        self.assertEqual(p9.snapshot(), before_p9)
        self.assertEqual(p13.snapshot(), before_p13)
        self.assertIsNone(p9.saved_fields)
        self.assertIsNone(p13.saved_fields)
        # 目标行只覆盖原文/截图/阶段标记
        self.assertEqual(p12.text, '新P12内容')
        self.assertEqual(p12.screenshot, 'new_p12.png')
        self.assertEqual(p12.current_stage, 0)
        self.assertEqual(p12.stage_status, 'done')      # 绝不写 needs_rerun
        self.assertEqual(p12.rerun_stages, '[]')
        self.assertNotIn('page_summary', p12.saved_fields)  # 画布级产物保留

    def test_global_artifacts_are_never_cleared(self):
        proto, _ = _make_proto()
        before = (proto.requirement_summary, proto.clarification_log,
                  proto.testcases_json, proto.smoke_json,
                  proto.stage_confirmations, proto.status, proto.current_stage)

        mw.apply_replacements_for_proto(proto, self._payload(), [2, 3])

        after = (proto.requirement_summary, proto.clarification_log,
                 proto.testcases_json, proto.smoke_json,
                 proto.stage_confirmations, proto.status, proto.current_stage)
        self.assertEqual(after, before)
        # save 只更新 extracted_json + work_log，绝不整行 save() 覆盖全局产物
        self.assertEqual(proto.saved_fields, ['extracted_json', 'work_log'])

    def test_extracted_json_replaced_exactly_by_page_no_and_name(self):
        proto, _ = _make_proto()
        mw.apply_replacements_for_proto(proto, self._payload(), [2])
        data = json.loads(proto.extracted_json)
        pages = data['pages']
        self.assertEqual(len(pages), 3)
        by_key = {(p['page_no'], p['page_name']): p for p in pages}
        self.assertEqual(by_key[(9, '教程说明')]['text'], '旧P9')           # 同名 P9 原样
        self.assertEqual(by_key[(12, '教程说明')]['text'], '新P12内容')      # 只替换 P12
        self.assertEqual(by_key[(13, '器械识别页')]['text'], '旧P13')       # 未勾选 P13 原样
        self.assertEqual(data['fused_requirements'],
                         [{'source_pages': ['教程说明'], 'requirement': '旧融合需求'}])
        self.assertEqual(data['generation_meta']['run_at'], '2026-12-02 11:15:49')

    def test_unchanged_page_is_skipped_and_all_skipped_raises(self):
        proto, pages = _make_proto()
        payload = self._payload()
        payload['items'][0]['changed'] = False
        with self.assertRaises(ValueError) as ctx:
            mw.apply_replacements_for_proto(proto, payload, [2])
        self.assertIn('未检测到变化', str(ctx.exception))
        self.assertIsNone(pages[1].saved_fields)

    def test_ambiguous_mapping_is_applied(self):
        proto, pages = _make_proto()
        payload = self._payload()
        payload['items'][0]['matched_by'] = 'ambiguous'
        payload['items'][0]['new_page_no'] = None
        result = mw.apply_replacements_for_proto(proto, payload, [2], mapping={2: 12})
        self.assertEqual(result['updated'], 1)
        self.assertEqual(pages[1].text, '新P12内容')

    def test_page_not_belonging_to_compare_is_rejected(self):
        proto, _ = _make_proto()
        with self.assertRaises(ValueError):
            mw.apply_replacements_for_proto(proto, self._payload(), [999])


class CompareStatusFileTests(SimpleTestCase):
    def test_status_file_roundtrip_and_ttl_guard(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(mw, 'MEDIA_ROOT', tmp):
            cid = 'a1b2c3d4e5f6'
            mw.write_compare_status('uuid1', cid, {'proto_id': 1, 'status': 'done'})
            data = mw.read_compare_status('uuid1', cid)
            self.assertEqual(data['status'], 'done')
            self.assertIsNone(mw.read_compare_status('uuid1', 'bad/id'))
            self.assertIsNone(mw.read_compare_status('other-uuid', cid))

            path = mw.compare_status_path('uuid1', cid)
            old = os.path.getmtime(path)
            os.utime(path, (old - mw.COMPARE_STATUS_TTL - 10,
                            old - mw.COMPARE_STATUS_TTL - 10))
            self.assertIsNone(mw.read_compare_status('uuid1', cid))

    def test_prune_keeps_only_recent_files(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(mw, 'MEDIA_ROOT', tmp):
            for i in range(5):
                mw.write_compare_status('uuid1', f'{i:012x}', {'proto_id': 1})
            mw.prune_compare_status('uuid1', keep=2)
            d = os.path.join(tmp, 'modao', 'uuid1', mw.COMPARE_STATUS_DIR)
            self.assertEqual(len([f for f in os.listdir(d) if f.endswith('.json')]), 2)


# ---------------------------------------------------------------------------
# 替换身份键（2026-12-02 修复）：新原型改名/重排页码不能污染 extracted_json
# ---------------------------------------------------------------------------
class ApplyReplacementIdentityTests(SimpleTestCase):
    def _renamed_payload(self):
        """产品把 P12 改名成「新教程」并重排页码到 P9 —— 库里行仍叫 P12。"""
        return {
            'proto_id': 138,
            'items': [
                {'page_id': 2, 'page_no': 12, 'page_name': '教程说明',
                 'changed': True, 'basis': 'screenshot_sha256', 'new_page_no': 9},
            ],
            'new_pages': [
                {'page_no': 9, 'page_name': '新教程', 'item_cid': 'CID-BRAND-NEW',
                 'text': '新原型内容', 'annotations': [], 'screenshot': 'brand_new.png',
                 'screenshot_sha256': 'f' * 64},
            ],
        }

    def test_entry_identity_keeps_old_page_no_and_name(self):
        """extracted_json 条目身份必须跟着库里旧行走，不能写成新原型页码/名字。"""
        proto, _ = _make_proto()
        mw.apply_replacements_for_proto(proto, self._renamed_payload(), [2])
        data = json.loads(proto.extracted_json)
        self.assertEqual(len(data['pages']), 3)
        keys = [(p['page_no'], p['page_name']) for p in data['pages']]
        self.assertIn((12, '教程说明'), keys)
        self.assertNotIn((9, '新教程'), keys)
        # 内容确实更新了
        hit = next(p for p in data['pages'] if (p['page_no'], p['page_name']) == (12, '教程说明'))
        self.assertEqual(hit['text'], '新原型内容')
        self.assertEqual(hit['screenshot'], 'brand_new.png')

    def test_entry_keeps_old_item_cid_anchor(self):
        """item_cid 是下次比对的锚点，不能被新页的 cid 静默覆盖（会造成误对齐）。"""
        proto, _ = _make_proto()
        mw.apply_replacements_for_proto(proto, self._renamed_payload(), [2])
        data = json.loads(proto.extracted_json)
        hit = next(p for p in data['pages'] if p['page_no'] == 12)
        self.assertEqual(hit['item_cid'], 'CID-P12')

    def test_no_duplicate_entries_after_rename(self):
        """旧实现整条覆盖会产生同名重复条目，修复后每个身份键只出现一次。"""
        proto, _ = _make_proto()
        mw.apply_replacements_for_proto(proto, self._renamed_payload(), [2])
        data = json.loads(proto.extracted_json)
        keys = [(p['page_no'], p['page_name']) for p in data['pages']]
        self.assertEqual(len(keys), len(set(keys)))


# ---------------------------------------------------------------------------
# 删除画布（2026-12-02）：按 id 精确删、同步清洗读取产物、全局产物不动
# ---------------------------------------------------------------------------
class DeletePagesTests(SimpleTestCase):
    def test_purge_uses_page_no_name_not_just_name(self):
        """P9 / P12 同名，删 P12 时 P9 的条目必须保留。"""
        data = {
            'pages': [
                {'page_no': 9, 'page_name': '教程说明', 'item_cid': 'CID-P9'},
                {'page_no': 12, 'page_name': '教程说明', 'item_cid': 'CID-P12'},
                {'page_no': 13, 'page_name': '器械识别页', 'item_cid': 'CID-P13'},
            ]
        }
        kept, purged = mw.purge_pages_from_extracted_json(data, [(12, '教程说明')])
        self.assertEqual(purged, 1)
        self.assertEqual([(p['page_no'], p['page_name']) for p in kept],
                         [(9, '教程说明'), (13, '器械识别页')])

    def test_delete_only_specified_id_among_same_name_pages(self):
        """只删 id=2 的 P12，同名的 P9(id=1) 与 P13(id=3) 一个字段都不动。"""
        proto, pages = _make_proto()
        p9, p12, p13 = pages
        before_p9, before_p13 = p9.snapshot(), p13.snapshot()

        result = mw.delete_pages_for_proto(proto, [2])

        self.assertEqual(result['deleted'], 1)
        self.assertEqual(result['page_ids'], [2])
        self.assertTrue(getattr(p12, 'deleted', False))
        self.assertFalse(getattr(p9, 'deleted', False))
        self.assertFalse(getattr(p13, 'deleted', False))
        self.assertEqual(p9.snapshot(), before_p9)
        self.assertEqual(p13.snapshot(), before_p13)
        self.assertIsNone(p9.saved_fields)
        self.assertIsNone(p13.saved_fields)
        self.assertEqual(proto.pages.count(), 2)

    def test_delete_purges_extracted_json_entry(self):
        proto, _ = _make_proto()
        result = mw.delete_pages_for_proto(proto, [2])
        data = json.loads(proto.extracted_json)
        self.assertEqual(result['purged_entries'], 1)
        self.assertEqual([(p['page_no'], p['page_name']) for p in data['pages']],
                         [(9, '教程说明'), (13, '器械识别页')])
        # fused_requirements / urls / 其它 generation_meta 原样保留
        self.assertEqual(data['fused_requirements'],
                         [{'source_pages': ['教程说明'], 'requirement': '旧融合需求'}])
        self.assertEqual(data['generation_meta']['run_at'], '2026-12-02 11:15:49')
        self.assertTrue(data['urls'])

    def test_delete_never_touches_global_artifacts(self):
        proto, _ = _make_proto()
        before = (proto.requirement_summary, proto.clarification_log,
                  proto.testcases_json, proto.smoke_json,
                  proto.stage_confirmations, proto.status, proto.current_stage)
        mw.delete_pages_for_proto(proto, [2, 3])
        after = (proto.requirement_summary, proto.clarification_log,
                 proto.testcases_json, proto.smoke_json,
                 proto.stage_confirmations, proto.status, proto.current_stage)
        self.assertEqual(after, before)
        # 只写 extracted_json + work_log，绝不整行 save() 覆盖全局产物
        self.assertEqual(proto.saved_fields, ['extracted_json', 'work_log'])
        self.assertIn('同步清理', proto.work_log)

    def test_delete_rejects_empty_or_foreign_ids(self):
        proto, _ = _make_proto()
        with self.assertRaises(ValueError):
            mw.delete_pages_for_proto(proto, [])
        with self.assertRaises(ValueError):
            mw.delete_pages_for_proto(proto, [999])
        with self.assertRaises(ValueError):
            mw.delete_pages_for_proto(proto, ['not-an-int'])

    def test_delete_multiple_pages_and_labels(self):
        proto, _ = _make_proto()
        result = mw.delete_pages_for_proto(proto, [2, 3])
        self.assertEqual(result['deleted'], 2)
        self.assertEqual(result['purged_entries'], 2)
        self.assertEqual(result['labels'], ['P12 教程说明', 'P13 器械识别页'])
        self.assertEqual(json.loads(proto.extracted_json)['pages'][0]['page_name'], '教程说明')


# ---------------------------------------------------------------------------
# 宽画布截图修复（2026-12-02）
# 墨刀按视口懒渲染画板：视口偏小时只截到左侧几个画板，分段只剩 seg1。
# 这类「截图分段不完整」必须能触发比对护栏（unreliable → 前端默认不勾选），
# 否则一张被裁掉的图会被当成可信差异替换进库（#138 P11 实测踩过）。
# ---------------------------------------------------------------------------
class WideCanvasGuardTests(SimpleTestCase):
    def setUp(self):
        _FakeExtractor.init_kwargs = []
        _FakeExtractor.sync_kwargs = []
        _FakeExtractor.result = {'pages': _fake_new_pages(), 'warnings': []}

    def _run(self, pages, warnings):
        _FakeExtractor.result = {'pages': pages, 'warnings': warnings}
        proto, _ = _make_proto()
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mw, 'MEDIA_ROOT', tmp), \
             patch('apps.requirement_analysis.modao_extractor.ModaoExtractor', _FakeExtractor):
            return mw.compare_pages_for_proto(proto, [2], 'c0ffee123456')

    def test_missing_segments_in_page_warning_marks_unreliable(self):
        """每页 extraction_warnings 里的缺段告警要被兜进顶层 warnings。"""
        pages = _fake_new_pages()
        pages[1]['extraction_warnings'] = [
            '截图分段不完整：预期 2 段、实际 1 段（画布 2978x993）；'
            '右侧/下方内容可能被裁掉，请人工核对']
        payload = self._run(pages, [])
        self.assertTrue(payload['unreliable'])
        self.assertTrue(any('截图分段不完整' in w for w in payload['warnings']))

    def test_missing_segments_in_top_warnings_marks_unreliable(self):
        payload = self._run(_fake_new_pages(), ['截图分段不完整：预期 2 段、实际 1 段'])
        self.assertTrue(payload['unreliable'])

    def test_wide_canvas_expand_failure_marks_unreliable(self):
        payload = self._run(_fake_new_pages(), ['宽画布预扩展失败，截图可能不完整'])
        self.assertTrue(payload['unreliable'])

    def test_normal_compare_stays_reliable(self):
        """正常读取不能被误标不可信，否则每次弹窗都默认不勾选、功能是废的。"""
        payload = self._run(_fake_new_pages(), [])
        self.assertFalse(payload['unreliable'])


class ScreenshotLinkTests(SimpleTestCase):
    """防止宽画布修复的关键接线被回退（CDP 参数、视口预扩展、告警汇总）。"""
    def _source(self):
        import inspect
        from apps.requirement_analysis import modao_extractor as me
        return inspect.getsource(me)

    def test_canvas_extent_probe_and_viewport_expansion_exist(self):
        s = self._source()
        self.assertIn('_MODAO_CANVAS_EXTENT_JS', s)
        self.assertIn('scrollWidth', s)
        self.assertIn('宽画布预扩展视口', s)

    def test_cdp_captures_beyond_viewport(self):
        s = self._source()
        self.assertIn("'captureBeyondViewport': True", s)
        self.assertNotIn("'captureBeyondViewport': False", s)

    def test_shot_warnings_are_consumed_into_top_warnings(self):
        s = self._source()
        self.assertIn('warnings.extend(_shot_warns)', s)
        self.assertIn('截图分段不完整', s)

    def test_extractor_starts_with_empty_shot_warnings(self):
        from apps.requirement_analysis.modao_extractor import ModaoExtractor
        with tempfile.TemporaryDirectory() as tmp:
            ex = ModaoExtractor(run_id='unit_probe', media_root=tmp)
            self.assertEqual(ex._shot_warnings, [])
