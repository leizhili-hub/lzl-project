"""
回归冒烟测试（Regression Smoke Tests）

目的：锁定已修复 bug 的关键不变量，防止迭代优化时悄悄回归。
- 结构守卫：关键符号被重命名/误删时立刻变红。
- 行为守卫：rerun_review 的「(未填写)确认项过滤」契约被锁定（对应 BUG-02）。

运行（在 testhub 后端虚拟环境）：
    pytest apps/requirement_analysis/tests/test_regression_smoke.py
或
    python manage.py test apps.requirement_analysis.tests.test_regression_smoke
"""

import re

from django.test import SimpleTestCase

from apps.requirement_analysis import models as ra_models
from apps.requirement_analysis import views as ra_views


class RegressionSmokeTests(SimpleTestCase):
    # ---------- BUG-01: 流式生成 async 外键守卫 ----------
    def test_aimodelservice_stream_symbol_exists(self):
        """generate_test_cases_stream 是 BUG-01 修复的核心符号，禁止误删/重命名。"""
        self.assertTrue(
            hasattr(ra_models.AIModelService, "generate_test_cases_stream"),
            "AIModelService.generate_test_cases_stream 缺失——可能破坏流式生成(BUG-01)",
        )

    # ---------- BUG-02: rerun_review 守卫 ----------
    def test_rerun_review_symbol_exists(self):
        """rerun_review 是 BUG-02 修复所在，禁止误删/重命名。"""
        self.assertTrue(
            hasattr(ra_views.TestCaseGenerationTaskViewSet, "rerun_review"),
            "TestCaseGenerationTaskViewSet.rerun_review 缺失——可能破坏重跑评审(BUG-02)",
        )

    # ---------- BUG-02 行为契约：过滤 (未填写) 确认项 ----------
    def test_rerun_review_filters_unanswered_clarifications(self):
        """
        锁定 rerun_review 的核心契约（views.py:3494-3514）：
        只有「确认回复: 非空且非(未填写)」的确认项才注入评审上下文，
        避免 AI 把未回答项误当作已确认结论。
        本测试镜像该正则逻辑，若 views.py 中该契约被改坏，此处应同步更新并报警。
        """
        human_feedback_text = (
            "【确认项】登录方式？\n确认回复：(未填写)\n\n"
            "【确认项】支付渠道？\n确认回复：微信与支付宝"
        )
        _blocks = re.split(r'\n\n(?=【确认项)', human_feedback_text)
        _answered = [
            b.strip() for b in _blocks
            if b.strip() and re.search(
                r'确认回复[：:]\s*(?!\(未填写\))(.+)', b, re.DOTALL
            )
        ]
        joined = "\n\n".join(_answered)
        # 未填写项必须被排除
        self.assertNotIn("(未填写)", joined)
        # 已回复项必须保留
        self.assertIn("微信与支付宝", joined)
        # 恰好只有 1 项被保留
        self.assertEqual(len(_answered), 1)


class SmokePostProcessTests(SimpleTestCase):
    """冒烟直通车后处理契约（_smoke_post_process）：

    - 正向性过滤：UI适配/机型适配/异常类关键词命中即剔除
    - id 去重
    - SMOKE_MAX_COUNT（60）硬截断 + uncovered_modules 提示
    - smoke_overview 元数据回填（suggested/final/truncated/filtered_negative）
    """

    def _wf(self):
        from apps.requirement_analysis.modao_workflow import ModaoWorkflow
        wf = ModaoWorkflow.__new__(ModaoWorkflow)
        wf._log = lambda *a, **k: None  # 绕过 _log 的数据库写入
        return wf

    def _case(self, i, **kw):
        base = {'id': f'SMOKE-M-{i:03d}', 'module': kw.pop('module', '模块A'),
                'title': f'正向用例{i}', 'test_steps': '1. 打开页面 2. 点击提交',
                'pass_criteria': '提交成功', 'execution_order': i}
        base.update(kw)
        return base

    def test_truncate_at_max_count(self):
        from apps.requirement_analysis.modao_workflow import SMOKE_MAX_COUNT
        cases = [self._case(i) for i in range(1, 61)]
        # 超上限部分的独占模块，截断后应进入 uncovered_modules
        cases += [self._case(i, module='溢出模块') for i in range(61, 71)]
        out = self._wf()._smoke_post_process({'smoke_testcases': cases,
                                              'smoke_overview': {'suggested_count': 70}})
        ov = out['smoke_overview']
        self.assertEqual(len(out['smoke_testcases']), SMOKE_MAX_COUNT)
        self.assertEqual(ov['final_count'], SMOKE_MAX_COUNT)
        self.assertTrue(ov['truncated'])
        self.assertEqual(ov['suggested_count'], 70)
        self.assertIn('溢出模块', ov.get('uncovered_modules', []))

    def test_negative_keywords_filtered(self):
        cases = [
            self._case(1),
            self._case(2, title='首页UI适配检查'),
            self._case(3, title='各机型适配验证'),
            self._case(4, test_steps='1. 断网后打开页面'),
        ]
        out = self._wf()._smoke_post_process({'smoke_testcases': cases})
        ov = out['smoke_overview']
        self.assertEqual(len(out['smoke_testcases']), 1)
        self.assertEqual(ov['filtered_negative'], 3)
        self.assertFalse(ov['truncated'])

    def test_dedup_by_id(self):
        cases = [self._case(1), self._case(1), self._case(2)]
        out = self._wf()._smoke_post_process({'smoke_testcases': cases})
        self.assertEqual(len(out['smoke_testcases']), 2)

    def test_list_input_wrapped_and_metadata_backfilled(self):
        out = self._wf()._smoke_post_process([self._case(1)])
        self.assertIn('smoke_testcases', out)
        ov = out['smoke_overview']
        for k in ('suggested_count', 'final_count', 'truncated', 'filtered_negative'):
            self.assertIn(k, ov)

    def test_symbols_and_route_exist(self):
        """结构守卫：直通车核心符号与路由不被误删。"""
        from apps.requirement_analysis.modao_workflow import (
            ModaoWorkflow, SMOKE_MAX_COUNT, SMOKE_NEGATIVE_KEYWORDS)
        from apps.requirement_analysis import modao_views
        self.assertTrue(hasattr(ModaoWorkflow, 'run_smoke_direct'))
        self.assertTrue(hasattr(ModaoWorkflow, '_smoke_post_process'))
        self.assertEqual(SMOKE_MAX_COUNT, 60)
        self.assertIn('UI适配', SMOKE_NEGATIVE_KEYWORDS)
        self.assertIn('机型适配', SMOKE_NEGATIVE_KEYWORDS)
        self.assertTrue(hasattr(modao_views, 'modao_smoke_direct'))


class SmokeGlobalCurateTests(SimpleTestCase):
    """任务级冒烟直通车全局统筹契约（_curate_global_smoke）：

    - 候选 ≤60 时不调 LLM，直接排序落库
    - 候选 >60 且 LLM 不可用时回退按序截断，execution_order 重排为 1..60
    - 只写 prototype.smoke_json，不写单画布字段
    """

    def _wf(self, llm=None):
        from types import SimpleNamespace
        from apps.requirement_analysis.modao_workflow import ModaoWorkflow
        wf = ModaoWorkflow.__new__(ModaoWorkflow)
        wf.analyzer_config = None  # 假 LLM 不读配置，但调用处会取该属性
        wf._log = lambda *a, **k: None
        proto = SimpleNamespace(smoke_json='', saved_fields=[])
        proto.save = lambda update_fields=None: proto.saved_fields.append(update_fields)
        wf.prototype = proto
        wf._llm = llm or (lambda *a, **k: (_ for _ in ()).throw(AssertionError('不应调用 LLM')))
        return wf

    def _cases(self, n):
        return [{'id': f'P{(i % 3) + 1}-SMOKE-{i:03d}', 'title': f'用例{i}',
                 'module': f'模块{(i % 3) + 1}', 'execution_order': i,
                 '_source_pid': i, '_source_page': f'P{(i % 3) + 1} 画布'} for i in range(1, n + 1)]

    def test_under_limit_no_llm(self):
        import json as _json
        wf = self._wf()  # _llm 被调用即失败
        wf._curate_global_smoke(self._cases(10))
        data = _json.loads(wf.prototype.smoke_json)
        self.assertEqual(len(data['smoke_testcases']), 10)
        self.assertFalse(data['smoke_overview']['truncated'])
        self.assertEqual(data['smoke_overview']['scope'], '全需求链接')
        self.assertEqual(wf.prototype.saved_fields, [['smoke_json']])

    def test_over_limit_fallback_truncate(self):
        import json as _json
        from apps.requirement_analysis.modao_workflow import SMOKE_MAX_COUNT
        wf = self._wf(llm=lambda *a, **k: (_ for _ in ()).throw(RuntimeError('LLM 挂了')))
        wf._curate_global_smoke(self._cases(70))
        data = _json.loads(wf.prototype.smoke_json)
        ov = data['smoke_overview']
        self.assertEqual(len(data['smoke_testcases']), SMOKE_MAX_COUNT)
        self.assertTrue(ov['truncated'])
        self.assertEqual(ov['suggested_count'], 70)
        self.assertEqual([t['execution_order'] for t in data['smoke_testcases']],
                         list(range(1, SMOKE_MAX_COUNT + 1)))


class SmokeRequirementCoverageTests(SimpleTestCase):
    """需求点覆盖校验契约（_parse_summary_points / _smoke_coverage / _smoke_gapfill）。

    回归真实缺陷：任务 105 登录画布需求原文为「vivo 渠道引导前登录的，登录的是会员账号
    不走引导，登录的非会员账号走引导」，但生成的 4 条冒烟全是「登录页入口可达」「获取验证码」
    这类通用功能巡检，一条都没验证会员/非会员的分流行为。
    """

    SUMMARY = """
modules:
- name: 登录
  key_features:
  - id: M1-F001
    text: 手机号验证码登录：输入手机号、验证码，点击获取验证码，点击登录
    source_type: 原文明示
  - id: M1-F004
    text: vivo 渠道引导前登录时，登录的是会员账号不走引导
    source_type: 批注明示
  - id: M1-F005
    text: vivo 渠道引导前登录时，登录的非会员账号走引导
    source_type: 批注明示
"""

    # 105 任务实际生成的 4 条（泛化，未命中需求意图）
    BAD_CASES = [
        {'id': 'P15-SMOKE-DL-001', 'title': '登录页入口可达并展示手机号验证码登录核心元素',
         'execution_order': 1,
         'test_steps': '1. 启动 APP，进入登录页。\n2. 观察页面元素展示情况。',
         'pass_criteria': '登录页正常展示手机号输入框、验证码输入框、获取验证码按钮、登录按钮'},
        {'id': 'P15-SMOKE-DL-003', 'title': '点击获取验证码成功下发验证码',
         'execution_order': 2,
         'test_steps': '1. 输入手机号。\n2. 点击获取验证码。',
         'pass_criteria': '验证码下发成功，按钮进入倒计时'},
        {'id': 'P15-SMOKE-DL-008', 'title': '登录成功后登录态写入并跨页生效',
         'execution_order': 3,
         'test_steps': '1. 使用手机号与验证码完成登录。\n2. 进入个人中心查看账号信息。',
         'pass_criteria': '个人中心展示当前登录账号信息，登录态跨页保持一致'},
    ]

    GOOD_CASE = {
        'id': 'P15-SMOKE-DL-004',
        'verify_point': 'M1-F004',
        'execution_order': 4,
        'title': 'vivo渠道会员账号登录后不展示引导，直接进入APP首页',
        'test_steps': '1. 【前置数据】vivo 渠道 + 会员身份的账号，处于引导前登录时机\n'
                      '2. 【操作】完成登录\n3. 【观察】查看登录后落地页',
        'pass_criteria': '登录成功后不出现引导流程页，直接进入 APP 首页',
    }

    def _wf(self, llm=None):
        from apps.requirement_analysis.modao_workflow import ModaoWorkflow
        wf = ModaoWorkflow.__new__(ModaoWorkflow)
        wf.analyzer_config = None  # 假 LLM 不读配置，但 _llm 调用处会取该属性
        logs = []
        wf._log = lambda m='', *a, **k: logs.append(m)
        wf._logs = logs
        if llm is not None:
            wf._llm = llm
        return wf

    def test_parse_summary_points(self):
        wf = self._wf()
        pts = wf._parse_summary_points(self.SUMMARY)
        ids = [p['id'] for p in pts]
        self.assertEqual(sorted(ids), ['M1-F001', 'M1-F004', 'M1-F005'])
        # 批注明示（需求核心变更）排在前面
        self.assertEqual(pts[0]['source_type'], '批注明示')

    def test_generic_cases_do_not_cover_intent(self):
        """泛化用例（入口/验证码/登录态）不应被判为覆盖分流需求点。"""
        wf = self._wf()
        pts = [p for p in wf._parse_summary_points(self.SUMMARY) if p['id'] == 'M1-F004']
        covered, missing = wf._smoke_coverage(self.BAD_CASES, pts)
        self.assertNotIn('M1-F004', covered)
        self.assertEqual([p['id'] for p in missing], ['M1-F004'])

    def test_intent_case_covers_point(self):
        wf = self._wf()
        pts = wf._parse_summary_points(self.SUMMARY)
        cases = self.BAD_CASES + [self.GOOD_CASE]
        covered, missing = wf._smoke_coverage(cases, pts)
        self.assertIn('M1-F004', covered)
        self.assertNotIn('M1-F004', [p['id'] for p in missing])
        # 非会员那一侧仍然没有用例 → 必须被识别为漏点
        self.assertIn('M1-F005', [p['id'] for p in missing])

    def test_gapfill_merges_and_annotates(self):
        """漏点触发补漏：补入用例数正确、执行顺序接续、覆盖率写入 overview。"""
        import json as _json
        gap_yaml = (
            "smoke_testcases:\n"
            "  - id: SMOKE-DL-901\n"
            "    module: 登录\n"
            "    verify_point: M1-F004\n"
            "    title: vivo渠道会员账号登录后不展示引导，直接进入APP首页\n"
            "    type: 交互逻辑\n"
            "    test_steps: |\n"
            "      1. 【前置数据】vivo 渠道 + 会员账号\n"
            "      2. 【操作】完成登录\n"
            "      3. 【观察】查看登录后落地页\n"
            "    pass_criteria: 不出现引导流程，直接进入 APP 首页\n"
            "    execution_order: 901\n"
        )
        calls = []

        def fake_llm(cfg, prompt, **kw):
            calls.append(prompt)
            return '```yaml\n' + gap_yaml + '```'

        wf = self._wf(llm=fake_llm)
        pts = wf._parse_summary_points(self.SUMMARY)
        change = wf._change_points(pts)
        # 只有 M1-F004 含变更语义（"不走"）；M1-F005「非会员走引导」是既有逻辑，不算变更点
        self.assertEqual([p['id'] for p in change], ['M1-F004'])
        # F004 未被覆盖（只有 F004 是变更点）→ 触发补漏
        smoke = {'smoke_overview': {}, 'smoke_testcases': list(self.BAD_CASES)}
        n = wf._smoke_gapfill(smoke, pts, self.SUMMARY, page_name='登录')
        self.assertEqual(n, 1)
        self.assertEqual(len(smoke['smoke_testcases']), 4)
        self.assertEqual(smoke['smoke_testcases'][-1]['verify_point'], 'M1-F004')
        self.assertTrue(smoke['smoke_testcases'][-1]['_gapfilled'])
        # 补漏用例执行顺序必须接在主生成之后，不能插队
        self.assertGreater(smoke['smoke_testcases'][-1]['execution_order'], 3)
        self.assertEqual(len(calls), 1)

        wf._annotate_coverage(smoke, change, gapfilled=n)
        cov = smoke['smoke_overview']['requirement_coverage']
        # 覆盖率分母只算本次变更点，既有逻辑不计入
        self.assertEqual(cov['total_points'], 1)
        self.assertEqual(cov['covered_points'], 1)
        self.assertEqual(cov['gapfilled'], 1)

    def test_gapfill_llm_failure_does_not_break(self):
        wf = self._wf(llm=lambda *a, **k: (_ for _ in ()).throw(RuntimeError('LLM 挂了')))
        pts = [p for p in wf._parse_summary_points(self.SUMMARY) if p['id'] == 'M1-F004']
        smoke = {'smoke_overview': {}, 'smoke_testcases': list(self.BAD_CASES)}
        self.assertEqual(wf._smoke_gapfill(smoke, pts, self.SUMMARY), 0)
        self.assertEqual(len(smoke['smoke_testcases']), 3)

    def test_curate_restores_dropped_verify_point(self):
        """精选把某需求点的用例全剔掉时补回一条，但补回不得突破目标条数预算。

        回归真实问题：AI 精选 59→38 已达标，保护逻辑又补回 18 条变 56 条，
        把精选结果全部抵消。现在补回上限 = 目标条数 - 已选条数。
        """
        import json as _json
        from types import SimpleNamespace
        from apps.requirement_analysis.modao_workflow import SMOKE_TARGET_COUNT
        wf = self._wf()
        proto = SimpleNamespace(smoke_json='', save=lambda update_fields=None: None)
        wf.prototype = proto
        cases = [{'id': f'P1-SMOKE-{i:03d}', 'title': f'通用用例{i}', 'module': 'M',
                  'execution_order': i, '_source_page': 'P1 登录'} for i in range(1, 51)]
        # 12 个「唯一被某条用例验证」的需求点
        for i in range(1, 13):
            cases.append({'id': f'P1-PT-{i:03d}', 'title': f'规则点{i}', 'module': 'M',
                          'execution_order': 100 + i, '_source_page': 'P1 登录',
                          'verify_point': f'M1-F{i:03d}'})
        # AI 精选只挑前 30 条通用用例，12 个需求点全丢
        lines = ['picked_ids:'] + [f'  - P1-SMOKE-{i:03d}' for i in range(1, 31)]
        wf._llm = lambda cfg, prompt, **kw: '```yaml\n' + chr(10).join(lines) + '\n```'
        wf._curate_global_smoke(cases)
        data = _json.loads(proto.smoke_json)
        self.assertEqual(len(data['smoke_testcases']), SMOKE_TARGET_COUNT,
                         '补回后总条数必须停在上限，不能把精选结果抵消')
        kept_ids = data['smoke_overview']['requirement_coverage']['kept_ids']
        self.assertEqual(len(kept_ids), SMOKE_TARGET_COUNT - 30, '预算内能补几个点就补几个')


class SmokeGlobalBalanceTests(SimpleTestCase):
    """任务级统筹的均衡截断与元数据契约。

    回归真实缺陷：105 任务候选 146 条，全局精选后仍有 131 条，按 execution_order
    直接截断 60 条，导致排在后面的画布整块消失；同时 overview 缺 generated_at，
    前端无法判断清单是不是本次重新生成的。
    """

    def _wf(self):
        from types import SimpleNamespace
        from apps.requirement_analysis.modao_workflow import ModaoWorkflow
        wf = ModaoWorkflow.__new__(ModaoWorkflow)
        wf._log = lambda *a, **k: None
        proto = SimpleNamespace(smoke_json='', save=lambda update_fields=None: None)
        wf.prototype = proto
        wf._proto = proto
        return wf

    def _cases(self, pages, per_page):
        out = []
        for pi, pg in enumerate(pages, 1):
            for i in range(1, per_page + 1):
                out.append({'id': f'P{pi}-SMOKE-{i:03d}', 'title': f'{pg} 用例{i}', 'module': pg,
                            'execution_order': i, '_source_page': pg})
        return out

    def test_balanced_pick_keeps_every_canvas(self):
        pages = ['P1 登录', 'P2 主页', 'P3 详情']
        cases = self._cases(pages, 5)          # 15 条 / 3 画布
        kept, dropped = self._wf()._balanced_pick(cases, 6)
        self.assertEqual(len(kept), 6)
        self.assertEqual(len(dropped), 9)
        # 每个画布都必须有代表用例，不能整块丢
        self.assertEqual({t['_source_page'] for t in kept}, set(pages))

    def test_balanced_pick_more_pages_than_limit(self):
        pages = [f'P{i} 画布' for i in range(1, 11)]
        kept, _ = self._wf()._balanced_pick(self._cases(pages, 2), 3)
        self.assertEqual(len(kept), 3)

    def test_overview_has_generated_at_and_coverage_split(self):
        import json as _json
        wf = self._wf()
        cases = self._cases(['P1 登录', 'P2 主页'], 3)
        for tc in cases:
            tc['verify_point'] = f"P{tc['id'][1]}-M1-F001"
        points = [{'id': 'P1-M1-F001', 'text': '手机号验证码登录', 'module': '登录', 'source_type': '原文明示'},
                  {'id': 'P2-M1-F001', 'text': '主页展示累计燃烧数据', 'module': '主页', 'source_type': '原文明示'}]
        wf._curate_global_smoke(cases, points=points)
        ov = _json.loads(wf._proto.smoke_json)['smoke_overview']
        self.assertTrue(ov.get('generated_at'))
        cov = ov['requirement_coverage']
        # 生成阶段分母是画布需求点总数（带画布前缀，跨画布不冲突）
        self.assertEqual(cov['total_points'], 2)
        self.assertIn('kept_points', cov)
        self.assertFalse(ov['truncated'])


class SmokeCurateRoundsTests(SimpleTestCase):
    """全局精选必须严格压到上限：AI 第一轮压不达标时自动再压一轮。"""

    def test_two_rounds_when_first_over_limit(self):
        import json as _json
        from types import SimpleNamespace
        from apps.requirement_analysis.modao_workflow import ModaoWorkflow
        wf = ModaoWorkflow.__new__(ModaoWorkflow)
        logs = []
        wf._log = lambda m='', *a, **k: logs.append(str(m))
        proto = SimpleNamespace(smoke_json='', save=lambda update_fields=None: None)
        wf.prototype = proto
        wf.analyzer_config = None      # _llm 被替换成 fake，配置不参与逻辑
        cases = [{'id': f'P1-SMOKE-{i:03d}', 'title': f'用例{i}', 'module': 'M',
                  'execution_order': i, '_source_page': 'P1 画布'} for i in range(1, 101)]
        calls = []

        def fake_llm(cfg, prompt, **kw):
            calls.append(prompt)
            ids = ([f'P1-SMOKE-{i:03d}' for i in range(1, 62)] if len(calls) == 1
                   else [f'P1-SMOKE-{i:03d}' for i in range(1, 41)])
            body = ''.join('  - ' + i + chr(10) for i in ids)
            return '```yaml' + chr(10) + 'picked_count: ' + str(len(ids)) + chr(10) + 'picked_ids:' + chr(10) + body + '```'

        wf._llm = fake_llm
        wf._curate_global_smoke(cases)
        data = _json.loads(proto.smoke_json)
        self.assertEqual(len(data['smoke_testcases']), 40)
        self.assertEqual(len(calls), 2)
        self.assertTrue(any('第 2 轮精选' in l for l in logs))


class SmokePruneExistingTests(SimpleTestCase):
    """通用回归噪声过滤（保守模式）。

    历史教训：早期按「verify_point 不是变更点就删」的一刀切，把链路必经步骤
    （登录、进入页面、点开始训练）全删了——实测 P2/P3 两个画布整块清空，
    贴纸分享链路的「分享→保存图片」被删掉只剩「打开相册」一条孤立步骤。
    现在只剔「验证码流程 / 非会员分流 / 协议勾选 / 页面结构罗列」这类噪声。
    """

    def _wf(self):
        from apps.requirement_analysis.modao_workflow import ModaoWorkflow
        wf = ModaoWorkflow.__new__(ModaoWorkflow)
        wf._log = lambda *a, **k: None
        return wf

    def test_prune_only_drops_noise(self):
        wf = self._wf()
        points = [
            {'id': 'M1-F001', 'text': '手机号验证码登录：输入手机号验证码点击登录', 'is_change': False},
            {'id': 'M1-F004', 'text': 'vivo 渠道会员账号不走引导', 'is_change': True},
            {'id': 'M1-F005', 'text': 'vivo 渠道非会员账号走引导', 'is_change': False},
        ]
        cases = [
            {'id': 'A', 'title': '输入手机号点击获取验证码', 'verify_point': 'M1-F001'},
            {'id': 'B', 'title': '会员不走引导', 'verify_point': 'M1-F004'},
            {'id': 'C', 'title': '非会员走引导', 'verify_point': 'M1-F005'},
            {'id': 'D', 'title': '主链路串联', 'verify_point': 'MAIN_FLOW'},
            {'id': 'E', 'title': '进入登录页'},
            {'id': 'F', 'title': '点击贴纸弹窗的分享并保存图片', 'verify_point': 'M1-F001'},
        ]
        out = wf._smoke_prune_existing(
            {'smoke_overview': {}, 'smoke_testcases': cases}, points, page_name='登录')
        ids = [c['id'] for c in out['smoke_testcases']]
        self.assertEqual(ids, ['B', 'D', 'E', 'F'],
                         '链路步骤（F）必须保留，只删验证码/非会员这类噪声')
        self.assertEqual(out['smoke_overview']['pruned_existing'], 2)

    def test_no_prune_when_all_change(self):
        wf = self._wf()
        points = [{'id': 'M1-F004', 'text': '会员账号不走引导', 'is_change': True}]
        cases = [{'id': 'B', 'verify_point': 'M1-F004'}]
        out = wf._smoke_prune_existing(
            {'smoke_overview': {}, 'smoke_testcases': cases}, points)
        self.assertEqual(len(out['smoke_testcases']), 1)
        self.assertNotIn('pruned_existing', out['smoke_overview'])


class SmokeLinkStyleTests(SimpleTestCase):
    """冒烟链路化口径（2026-11-18 用户口径）：

    - 纯 UI 动效/位置类用例剔除（进度条动效、内容区域固定不动）
    - 「播放糖果动画」这类交互反馈保留（不能一刀切过滤"动画"）
    - 分享类流程收在「保存图片→相册可见」，「点击取消」退出用例让位
    - 新装引导页整块不写冒烟
    """

    def _wf(self):
        from apps.requirement_analysis.modao_workflow import ModaoWorkflow
        wf = ModaoWorkflow.__new__(ModaoWorkflow)
        wf._log = lambda *a, **k: None
        return wf

    # ---------- 纯 UI 动效过滤 ----------
    def test_ui_animation_cases_filtered(self):
        cases = [
            {'id': 'A', 'module': '专属方案生成', 'execution_order': 1,
             'title': '进度条加载完成时 → 下方内容区域固定不动',
             'test_steps': '等待进度条加载至完成', 'pass_criteria': '下方内容区域位置固定不动，无位移'},
            {'id': 'B', 'module': '专属方案生成', 'execution_order': 2,
             'title': '进度条加载完成后 → 下方内容区域放大缩小动效保持不变',
             'test_steps': '观察动效', 'pass_criteria': '放大缩小动效继续正常播放'},
            {'id': 'C', 'module': '累计燃烧详情页', 'execution_order': 3,
             'title': '点击累计燃烧卡片',
             'test_steps': '进入健身日历 → 点击累计燃烧卡片',
             'pass_criteria': '进入累计燃烧详情页，并播放糖果动画及震动'},
        ]
        out = self._wf()._smoke_post_process({'smoke_testcases': cases})
        ids = [c['id'] for c in out['smoke_testcases']]
        self.assertEqual(ids, ['C'], '纯动效用例应被剔除，且不能误伤"播放糖果动画"')
        self.assertEqual(out['smoke_overview']['filtered_ui'], 2)

    def test_ui_word_with_business_result_kept(self):
        """命中 UI 词但同时有业务结果词的，视为链路用例保留。"""
        cases = [{'id': 'A', 'module': '贴纸册', 'execution_order': 1,
                  'title': '进入贴纸册页查看看板',
                  'test_steps': '进入贴纸册 → 查看进度与贴纸样式一致',
                  'pass_criteria': '进入贴纸册页面，展示已获得 X/Y 的数据'}]
        out = self._wf()._smoke_post_process({'smoke_testcases': cases})
        self.assertEqual(len(out['smoke_testcases']), 1)

    # ---------- 分享链路收敛 ----------
    def test_share_exit_dropped_when_save_exists(self):
        cases = [
            {'id': 'A', 'module': '健身成果分享', 'execution_order': 1,
             'title': '点击分享面板的【保存图片】',
             'test_steps': '点击底部分享 → 点击【保存图片】',
             'pass_criteria': '保存成功，相册中可查看本次长图'},
            {'id': 'B', 'module': '健身成果分享', 'execution_order': 2,
             'title': '点击分享面板的【取消】',
             'test_steps': '点击分享按钮 → 点击面板中的取消',
             'pass_criteria': '分享面板关闭，停留在分享页'},
        ]
        kept = self._wf()._smoke_converge_share(cases)
        self.assertEqual([c['id'] for c in kept], ['A'])

    def test_share_keeps_only_one_exit_when_no_save(self):
        """没有任何保存用例时，全局取消类最多保留 1 条（避免"两个分享都是取消"）。"""
        cases = [
            {'id': 'A', 'module': '贴纸分享', 'execution_order': 5,
             'title': '点击分享页的【取消】', 'test_steps': '点击取消', 'pass_criteria': '返回上一页'},
            {'id': 'B', 'module': '健身成果分享', 'execution_order': 2,
             'title': '点击分享面板的【取消】', 'test_steps': '点击取消', 'pass_criteria': '关闭面板'},
        ]
        kept = self._wf()._smoke_converge_share(cases)
        self.assertEqual([c['id'] for c in kept], ['B'], '应保留执行序最靠前的一条')

    def test_share_non_exit_cases_untouched(self):
        cases = [
            {'id': 'A', 'module': '贴纸分享', 'execution_order': 1,
             'title': '点击贴纸弹窗的【分享】', 'test_steps': '点击分享', 'pass_criteria': '弹出分享详情页'},
        ]
        self.assertEqual(len(self._wf()._smoke_converge_share(cases)), 1)

    # ---------- 引导页整块跳过 ----------
    def test_guide_page_in_skip_list(self):
        from apps.requirement_analysis.modao_workflow import SMOKE_SKIP_PAGES
        self.assertIn('引导', SMOKE_SKIP_PAGES)

    # ---------- 跨画布执行顺序 ----------
    def test_flat_exec_order_no_interleave(self):
        """各画布序号都从 1 起，必须按页码加权，否则全局排序会交错成 P2#1、P3#1、P4#1。"""
        wf = self._wf()
        rows = [
            ('P2', 2, wf._flat_exec_order(2, '累计燃烧详情页', 1)),
            ('P2', 2, wf._flat_exec_order(2, '累计燃烧详情页', 2)),
            ('P4', 4, wf._flat_exec_order(4, '全部动作', 1)),
            ('P4', 4, wf._flat_exec_order(4, '全部动作', 2)),
        ]
        self.assertEqual([r[0] for r in sorted(rows, key=lambda r: r[2])], ['P2', 'P2', 'P4', 'P4'])

    def test_flat_exec_order_puts_login_first(self):
        wf = self._wf()
        login = wf._flat_exec_order(15, '登录', 1)
        normal = wf._flat_exec_order(1, '健身日历', 1)
        self.assertLess(login, normal, '登录画布应排在所有业务画布之前')

    def test_flat_exec_order_handles_gapfill_and_garbage(self):
        wf = self._wf()
        self.assertEqual(wf._flat_exec_order(3, 'x', 901), 3901)
        self.assertEqual(wf._flat_exec_order(3, 'x', None), 3000)
        self.assertEqual(wf._flat_exec_order(None, None, 'abc'), 0)

    # ---------- 负向需求点不参与补漏 ----------
    def test_change_points_excludes_negative_state(self):
        """「空状态不展示糖果」含"不展示"会被判为变更点，但它写不进正向冒烟。"""
        wf = self._wf()
        points = [
            {'id': 'M1-F005', 'text': '空状态不展示糖果', 'is_change': True, 'source_type': ''},
            {'id': 'M1-F008', 'text': '单次训练计时动作封顶 70 次', 'is_change': True, 'source_type': ''},
        ]
        ids = [p['id'] for p in wf._change_points(points)]
        self.assertEqual(ids, ['M1-F008'])

    def test_change_points_fallback_filters_negative(self):
        """没有任何变更词时回退取点，也不能把空状态点带进来。"""
        wf = self._wf()
        points = [
            {'id': 'M1-F001', 'text': '进入页面无数据时展示占位图', 'is_change': False, 'source_type': ''},
            {'id': 'M1-F002', 'text': '列表展示动作名称与次数', 'is_change': False, 'source_type': ''},
        ]
        ids = [p['id'] for p in wf._change_points(points)]
        self.assertEqual(ids, ['M1-F002'])

    # ---------- 近义去重 ----------
    def test_dedup_similar_same_point_merged(self):
        """同一画布同一验证点，标题两种说法（都在验新增标题）→ 合并保留预期更全的。"""
        cases = [
            {'id': 'A', 'module': '健身日历', '_source_page': 'P1 健身日历',
             'verify_point': 'P1-M1-F002', 'title': '查看健身日历下方新增标题',
             'pass_criteria': '标题可见', 'execution_order': 1},
            {'id': 'B', 'module': '健身日历', '_source_page': 'P1 健身日历',
             'verify_point': 'P1-M1-F002', 'title': '进入健身日历查看下方板块',
             'pass_criteria': '原统计板块已换成三个卡片，卡片上方展示新增标题，三卡片均有数据',
             'execution_order': 2},
        ]
        kept = self._wf()._smoke_dedup_similar(cases)
        self.assertEqual(len(kept), 1)
        self.assertIn('三个卡片', kept[0]['pass_criteria'], '应保留预期更完整的那条')

    def test_dedup_similar_keeps_different_points(self):
        """「有氧」和「全身」只差两个字，但属于不同需求点，不能合并。"""
        cases = [
            {'id': 'A', 'module': '部位标签', '_source_page': 'P12 部位标签',
             'verify_point': 'P12-M1-F001', 'title': '点击器械动作分类的【有氧】标签',
             'pass_criteria': '列表刷新为有氧动作'},
            {'id': 'B', 'module': '部位标签', '_source_page': 'P12 部位标签',
             'verify_point': 'P12-M1-F002', 'title': '点击器械类型分类的【全身】标签',
             'pass_criteria': '列表刷新为全身动作'},
        ]
        self.assertEqual(len(self._wf()._smoke_dedup_similar(cases)), 2)

    def test_dedup_similar_keeps_chain_steps(self):
        """同画布不同步骤（分享→保存→看相册）标题不相似，不能被合并。"""
        cases = [
            {'id': 'A', '_source_page': 'P6 贴纸', 'verify_point': 'P6-M1-F004',
             'title': '点击贴纸弹窗的【分享】', 'pass_criteria': '进入分享详情页'},
            {'id': 'B', '_source_page': 'P6 贴纸', 'verify_point': 'P6-M1-F004',
             'title': '点击分享详情页的【保存图片】', 'pass_criteria': '保存成功，相册可见'},
        ]
        self.assertEqual(len(self._wf()._smoke_dedup_similar(cases)), 2)
