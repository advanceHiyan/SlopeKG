"""专家附表与国标原表。目录和计算共用同一组分档。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    title: str
    code: str
    bands: tuple
    scores: tuple
    weight: str
    unit: str = ""
    note: str = ""

    def logic(self):
        bands = "、".join(f"{b}→{s}分" for b, s in zip(self.bands, self.scores))
        weight = "共用地表水作用权重0.02，合成方式未说明" if not self.weight else f"权重{self.weight}"
        return f"{self.unit} {bands}。{weight}。{self.note}".strip()


_STRUCTURE = ("反向坡", "横向坡", "切向坡", "顺倾坡", "土质坡")
_DISTANCE = (">300", "100～300", "50～100", "10～50", "<10")
_DENSITY = ("0～1", "1～3", "3～5", ">5")
_WET = ("岩土体干燥、地表无泉水出露", "岩土体较湿润、偶有泉水", "岩土体潮湿，有积水或泉水")
_DEFORM = ("无变形", "弱变形", "中变形", "强变形")
_RAIN = ("<30", "30～50", "50～120", ">120")
_ACTIVITY = ("微弱", "中等", "强烈")
_ACTIVITY_NOTE = "微弱指坡内及附近无工程活动；中等指坡内或坡脚小规模挖方卸载、坡顶小面积轻载或其他扰动；" "强烈指坡脚大面积挖方卸载或坡顶大面积加载。"
_PROTECTION = ("有防护工程且正常、合理运行", "有防护工程，但设计、运行不太规范", "无或者防护工程形同虚设甚至加剧变形")
_FACILITY = "protection_engineering.has_protection"
_EROSION = ("无坡脚河流侵蚀", "有坡脚河流侵蚀")
_TYPE = "hazard_site.type"
_TABLES = {
    "annex9": (
        "附表九斜坡危险性评价表",
        (
            Item("坡度", "slope_gradient", ("<30", "30～40", ">40"), (85, 55, 20), "0.15", "°"),
            Item(
                "坡高", "slope_height_m", ("0～5", "6～20", "21～50", "51～80", ">81"), (90, 65, 38, 18, 5), "0.02", "m"
            ),
            Item("临空高度", "free_face_height_m", ("0～3", "3～5", "5～10", ">10"), (90, 65, 38, 10), "0.08", "m"),
            Item(
                "工程地质岩组",
                "engineering_geological_group",
                ("坚硬岩体", "较坚硬岩体", "较软弱岩体", "软弱岩体", "松散岩体"),
                (90, 70, 50, 30, 10),
                "0.075",
                note="原表举例包括花岗岩、灰岩等。结合岩性、结构及风化资料判断并说明依据。",
            ),
            Item("斜坡结构", "slope_structure", _STRUCTURE, (90, 70, 50, 30, 10), "0.13"),
            Item("距断层距离", "fault_distance_m", _DISTANCE, (90, 70, 50, 30, 10), "0.01", "m"),
            Item("断裂密度", "fault_density", _DENSITY, (90, 66, 36, 10), "0.05", "条/单元"),
            Item(
                "岩土体结构",
                "geologic_structure",
                ("整体状结构", "块状结构", "层状结构", "碎裂状结构", "散体状结构"),
                (90, 70, 50, 30, 10),
                "0.025",
            ),
            Item("地表沟谷密度", "valley_density", _DENSITY, (90, 66, 36, 10), "", "条/单元"),
            Item("坡脚河流侵蚀", "toe_erosion", _EROSION, (75, 25), ""),
            Item("地下水", "groundwater", _WET, (86, 56, 20), "0.055"),
            Item("地表变形", "surface_deformation_grade", _DEFORM, (90, 66, 36, 10), "0.20"),
            Item("日降雨量", "daily_rainfall_mm", _RAIN, (90, 66, 36, 10), "0.04", "mm/d"),
            Item("人类工程活动", "human_activity", _ACTIVITY, (86, 56, 20), "0.10", note=_ACTIVITY_NOTE),
            Item("斜坡防护", "facility_function", _PROTECTION, (86, 56, 20), "0.03"),
        ),
    ),
    "annex10": (
        "附表十滑坡危险性评价表",
        (
            Item("坡高", "slope_height_m", ("0～10", "10～30", "30～50", ">50"), (90, 65, 35, 10), "0.087", "m"),
            Item(
                "坡度",
                "slope_gradient",
                ("0～10", "10～25", "25～40", "40～50", ">50"),
                (90, 65, 25, 55, 85),
                "0.25",
                "°",
            ),
            Item("斜坡结构", "slope_structure", _STRUCTURE, (90, 70, 50, 30, 10), "0.10"),
            Item("岩土体结构", "geologic_structure", ("块状结构", "层状结构", "碎裂结构", "散体结构"), (90, 65, 35, 10), "0.05"),
            Item("距断层距离", "fault_distance_m", _DISTANCE, (90, 70, 50, 30, 10), "0.02", "m"),
            Item("断裂密度", "fault_density", _DENSITY, (90, 65, 35, 10), "0.035", "条/单元"),
            Item("地表沟谷密度", "valley_density", _DENSITY, (90, 65, 35, 10), "0.012", "条/单元"),
            Item("坡脚河流侵蚀", "toe_erosion", _EROSION, (75, 25), "0.04"),
            Item("地下水", "groundwater", _WET, (90, 55, 20), "0.055"),
            Item("变形迹象", "surface_deformation_grade", _DEFORM, (90, 65, 35, 10), "0.215"),
            Item("日降雨量", "daily_rainfall_mm", _RAIN, (90, 65, 35, 10), "0.066", "mm/d"),
            Item("人类工程活动", "human_activity", _ACTIVITY, (90, 55, 20), "0.045", note=_ACTIVITY_NOTE),
            Item("斜坡防护", "facility_function", _PROTECTION, (90, 55, 20), "0.025"),
        ),
    ),
}

_TOTAL = "总分0～30高、30～70中等、70～100低。30、70保留两档。只表示表内危险性，不换算为项目风险。"
_LIMITS = {
    "annex9": "14个独立权重合计0.985。沟谷密度与坡脚河流侵蚀共用0.02，合成方法未明。列出已确定的贡献和不同解释的影响，保留原权重。",
    "annex10": "同一滑坡调查单元共13项，权重合计1.000。",
}


# GB/T 40112 表14。每项先有地下水，后无地下水。括号内为中等发育闭区间
# （坡高 m，岩层或结构面倾角 °），大于上限为强、小于下限为弱。
GB14 = {
    "滨海堆积、湖沼沉积": (((2, 4), None), ((3, 5), None)),
    "大陆流水堆积、风积、坡积、残积、人工堆积": (((5, 10), None), ((10, 20), None)),
    "风化带、构造破碎带、成岩程度较差的泥岩": (((5, 10), (8, 15)), ((10, 15), (10, 15))),
    "有泥页岩软弱夹层的层状岩体": (((8, 15), (8, 12)), ((15, 20), (12, 18))),
    "均质较坚硬的碎屑岩和碳酸岩类层状岩体": (((10, 20), (12, 18)), ((15, 30), (15, 20))),
    "较完整坚硬的变质岩和岩浆岩类": (((15, 25), (15, 20)), ((20, 40), (15, 20))),
}
GB14_EROSION = ("有流土有掉块", "有流土", "无流土无掉块")
GB14_DEFORMATION = ("中下部有轻微变形", "上部有轻微变形", "无坡面变形")
GB15 = {"deaths": (3, 10), "loss_wan": (100, 500), "exposed": (10, 100), "potential_loss_wan": (100, 500)}
GB17 = {
    "大": {"强": "大", "中等": "大", "弱": "中等"},
    "中等": {"强": "大", "中等": "中等", "弱": "中等"},
    "小": {"强": "中等", "中等": "小", "弱": "小"},
}


def gb14_criteria():
    def span(bounds):
        height, dip = bounds
        return f"坡高 {height[0]}～{height[1]} m" + (f"，倾角 {dip[0]}～{dip[1]}°" if dip else "")

    return [dict(title=name, logic=f"有地下水 · {span(wet)}\n无地下水 · {span(dry)}")
            for name, (wet, dry) in GB14.items()] + [
        dict(title="岩层或结构面和坡向关系", logic="强发育为相同，中等为相同或斜交，弱为相反或斜交。表中第一组岩体有地下水时，弱发育也列相同。"),
        dict(title="流土或掉块、坡面变形", logic="\n".join(
            f"{level}发育 · {flow}，{deform}" for level, flow, deform in
            zip(("强", "中等", "弱"), GB14_EROSION, GB14_DEFORMATION))),
    ]


def catalog():
    return [
        dict(
            method=key,
            title=title,
            source=title + ".docx 双栏评分表及底部危险性等级栏",
            logic="以下档位保留原表空档及重叠。" + _LIMITS[key],
            fields=[i.code for i in items] + [_TYPE, _FACILITY, "material_nature"],
            output=_TOTAL,
            criteria=[dict(title=i.title, logic=i.logic()) for i in items],
        )
        for key, (title, items) in _TABLES.items()
    ]
