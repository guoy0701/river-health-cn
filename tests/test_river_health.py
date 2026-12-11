import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import river_health as rh  # noqa: E402

DEMO = os.path.join(os.path.dirname(HERE), 'examples', 'demo_rivers.csv')


class TestTables(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(rh.classify('河流', 3000), 'A')
        self.assertEqual(rh.classify('河流', 2999), 'B')
        self.assertEqual(rh.classify('河流', 200), 'B')
        self.assertEqual(rh.classify('河流', 199.9), 'C')
        self.assertEqual(rh.classify('湖泊', 20), 'A')
        self.assertEqual(rh.classify('湖泊', 5), 'B')
        self.assertEqual(rh.classify('湖泊', 4.9), 'C')

    def test_grade(self):
        self.assertEqual(rh.grade(90), ('一类', '非常健康'))
        self.assertEqual(rh.grade(89.99), ('二类', '健康'))
        self.assertEqual(rh.grade(75), ('二类', '健康'))
        self.assertEqual(rh.grade(60), ('三类', '亚健康'))
        self.assertEqual(rh.grade(40), ('四类', '不健康'))
        self.assertEqual(rh.grade(39.9), ('五类', '劣态'))

    def test_natural_shore_steps(self):
        self.assertEqual(rh.score_natural_shore(100), 100)
        self.assertEqual(rh.score_natural_shore(95), 80)      # (90,95] 档
        self.assertEqual(rh.score_natural_shore(95.01), 100)
        self.assertEqual(rh.score_natural_shore(78.1), 40)
        self.assertEqual(rh.score_natural_shore(60), 0)
        self.assertAlmostEqual(rh.natural_shore_rate(9.6, 2.1), 78.125)

    def test_veg(self):
        self.assertAlmostEqual(rh.score_veg_direct(35), 45.8333, places=3)
        self.assertEqual(rh.score_veg_direct(0), 0)
        self.assertEqual(rh.score_veg_direct(100), 100)
        self.assertEqual(rh.score_veg_reference(50, 45), 100)   # 比参考点还好
        self.assertAlmostEqual(rh.score_veg_reference(48, 64), 50.0)

    def test_eco_flow(self):
        self.assertAlmostEqual(rh.score_eco_flow(18, 46), 72.0)
        self.assertEqual(rh.score_eco_flow(4.9, 60), 0)
        self.assertEqual(rh.score_eco_flow(30, 9), 0)
        self.assertEqual(rh.score_eco_flow(35, 55), 100)
        self.assertAlmostEqual(rh.score_runoff_keep(85), 87.5)

    def test_min_level(self):
        self.assertEqual(rh.min_level_grade([10] * 100, 9)[0], 100)
        lv = [10] * 50 + [8.5] + [10] * 50
        self.assertEqual(rh.min_level_grade(lv, 9)[0], 75)      # 一天低于，3d 均值 9.5
        lv = [10] * 50 + [8, 8, 8] + [10] * 50
        self.assertEqual(rh.min_level_grade(lv, 9)[0], 50)      # 3d 均值 8，7d 均值 >9
        lv = [10] * 50 + [8] * 7 + [10] * 50
        self.assertEqual(rh.min_level_grade(lv, 9)[0], 30)
        lv = [8.9] * 70
        self.assertEqual(rh.min_level_grade(lv, 9)[0], 0)

    def test_wq_class(self):
        self.assertEqual(rh.wq_class_one('氨氮', 0.15), 'I')
        self.assertEqual(rh.wq_class_one('氨氮', 0.16), 'II')
        self.assertEqual(rh.wq_class_one('氨氮', 2.01), '劣V')
        self.assertEqual(rh.wq_class_one('溶解氧', 7.5), 'I')
        self.assertEqual(rh.wq_class_one('溶解氧', 4.9), 'IV')
        self.assertEqual(rh.wq_class_one('溶解氧', 1.9), '劣V')
        self.assertEqual(rh.wq_class_one('总磷', 0.06), 'II')
        self.assertEqual(rh.wq_class_one('总磷', 0.06, lake=True), 'IV')
        self.assertEqual(rh.wq_class_one('化学需氧量', 15), 'I')
        self.assertEqual(rh.wq_class_one('pH', 9.2), '劣V')
        worst, _, missing = rh.wq_evaluate({'pH': 7, '溶解氧': 6, '高锰酸盐指数': 5, '氨氮': 1.2, '总磷': 0.1, '总氮': 3})
        self.assertEqual(worst[0], '氨氮')        # 河流不评总氮
        self.assertEqual(worst[2], 'IV')
        self.assertEqual(missing, [])

    def test_ei(self):
        self.assertAlmostEqual(rh.ei_score('总磷', 0.025), 40)
        self.assertAlmostEqual(rh.ei_score('叶绿素a', 0.018), 55)
        self.assertAlmostEqual(rh.ei_score('透明度', 0.8), 54)
        self.assertAlmostEqual(rh.ei_score('透明度', 1.5), 40)
        self.assertAlmostEqual(rh.ei_score('总氮', 16), 100)
        ei, _ = rh.lake_ei({'总磷': 0.06, '总氮': 1.12, '叶绿素a': 0.018, '高锰酸盐指数': 4.8, '透明度': 0.8})
        self.assertAlmostEqual(ei, 54.84, places=2)
        self.assertEqual(rh.ei_state(ei), '轻度富营养')

    def test_trophic_table_versions(self):
        self.assertEqual(rh.score_trophic(15, '2023'), 100)
        self.assertLess(rh.score_trophic(15, '2020'), 100)
        self.assertAlmostEqual(rh.score_trophic(54.84), 43.8667, places=3)

    def test_fish_phyto_flood(self):
        s, foei = rh.score_fish_keep(31, 48)
        self.assertAlmostEqual(s, 47.5, places=2)
        self.assertAlmostEqual(rh.score_shannon(2.35), 74)
        self.assertAlmostEqual(rh.shannon([1, 1, 1, 1]), 2.0)
        self.assertEqual(rh.parse_counts('鲫:12；鲤：5，草鱼:3'), [12, 5, 3])
        self.assertAlmostEqual(rh.score_phyto(620)[0], 37.6)
        self.assertAlmostEqual(rh.score_phyto(200, 20)[0], 60)
        self.assertAlmostEqual(rh.flood_rate(15600, 18200, 11, 14), 82.1429, places=3)
        self.assertEqual(rh.flood_rate(90, 100), 90)
        self.assertAlmostEqual(rh.score_flood(82.142857), 45.238, places=2)


class TestScore(unittest.TestCase):
    def setUp(self):
        self.res = {n: rh.evaluate_river(n, rs) for n, rs in rh.group_rivers(rh.read_rows(DEMO))}

    def test_c_river(self):
        r = self.res['示例甲河']
        self.assertEqual(r['分类'], 'C')
        self.assertEqual(r['综合赋分'], 85.57)
        self.assertEqual(r['健康类别'], '二类')
        self.assertTrue(r['完整'])

    def test_b_river(self):
        r = self.res['示例丁江']
        self.assertEqual(r['分类'], 'B')
        self.assertEqual(r['综合赋分'], 64.5)
        self.assertEqual([k for k, _, _ in r['问题']], ['鱼类', '防洪达标率'])

    def test_b_lake(self):
        r = self.res['示例戊湖']
        self.assertEqual(r['综合赋分'], 67.77)
        self.assertIn('湖泊营养状态', r['指标'])

    def test_no_flood_requirement_moves_weight(self):
        rows = [{'河湖名称': 'X', '类型': '河流', '面积km2': '500', '岸稳定性': '稳定', '植被覆盖率%': '80',
                 'pH': '7', '溶解氧': '8', '高锰酸盐指数': '2', '氨氮': '0.1', '总磷': '0.02',
                 '枯水期最小日均流量占比%': '40', '丰水期最小日均流量占比%': '60', '鱼类现状种数': '10', '鱼类历史种数': '10',
                 '防洪要求': '无', '公众满意度': '50'}]
        r = rh.evaluate_river('X', rows)
        self.assertNotIn('防洪达标率', r['权重'])
        self.assertAlmostEqual(r['权重']['公众满意度'], 0.3)
        self.assertTrue(r['完整'])

    def test_incomplete(self):
        rows = [{'河湖名称': 'Y', '类型': '河流', '面积km2': '50', '岸稳定性': '稳定', '植被覆盖率%': '80',
                 'pH': '7', '溶解氧': '8', '高锰酸盐指数': '2', '氨氮': '0.1', '总磷': '0.02'}]
        r = rh.evaluate_river('Y', rows)
        self.assertFalse(r['完整'])
        self.assertEqual(r['缺项'], ['公众满意度'])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(rh.main(['score', DEMO, '--out', d]), 0)
            for f in ('summary.csv', 'report.md', 'C类评价表.md', 'result.json'):
                self.assertTrue(os.path.exists(os.path.join(d, f)))
            self.assertEqual(rh.main(['score', DEMO, '--out', d, '--strict']), 1)
            t = os.path.join(d, 't.csv')
            self.assertEqual(rh.main(['template', t]), 0)
            lv = os.path.join(d, 'lv.csv')
            with open(lv, 'w', encoding='utf-8') as f:
                f.write('日期,水位\n' + ''.join(f'2026-01-{i:02d},10\n' for i in range(1, 31)))
            self.assertEqual(rh.main(['level', lv, '--min-level', '9']), 0)


if __name__ == '__main__':
    unittest.main()
