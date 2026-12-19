from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ModelGuide:
    display_name: str
    approach: str
    explanation: str
    input_labels: dict[str, str]
    result_labels: dict[str, str]
    formula_explanation: str = ""
    formula_legend: dict[str, str] = field(default_factory=dict)
    input_explanations: dict[str, str] = field(default_factory=dict)


MODEL_GUIDES: dict[str, ModelGuide] = {
    "pb_roe": ModelGuide(
        display_name="PB-ROE",
        approach=(
            "金融企业的价值主要来自净资产和持续资本回报，"
            "适合用 ROE 与必要回报率估算合理 PB。"
        ),
        explanation=(
            "PB-ROE 关注每单位净资产能创造多少回报。"
            "金融企业依靠留存资本继续创造利润，因此不能只看单期利润。"
            "ROE 越高、投资者要求的回报越低，市场通常愿意给更高 PB；"
            "如果 ROE 低于必要回报率，合理 PB 会被压低。"
        ),
        input_labels={
            "roe": "三年平均 ROE",
            "roe_ttm": "最新 TTM ROE",
            "growth": "长期增长",
            "required_return": "必要回报率",
            "book_value_per_share": "每股净资产",
        },
        result_labels={
            "fair_pb": "合理 PB",
            "fair_price": "合理股价",
        },
        formula_explanation=(
            "公式先计算合理 PB：把 ROE 超过长期增长的部分，"
            "除以投资者要求回报率超过长期增长的部分。"
            "再用合理 PB 乘以每股净资产，得到每股合理价值。"
        ),
        formula_legend={
            "ROE_{3y}": "三年平均 ROE",
            "ROE_{TTM}": "最新 TTM ROE",
            "ROE_s": "估值采用 ROE",
            "g": "长期增长",
            "r": "必要回报率",
            "PB_{fair}": "合理 PB",
            "BPS": "每股净资产",
        },
        input_explanations={
            "roe": (
                "这里展示最近三年年度 ROE 的均值。"
                "非周期公司若最新 TTM ROE 为正且低于三年均值，"
                "估值取两者较低值，避免把历史高 ROE 机械外推；"
                "周期公司保留跨周期正常化口径。"
            ),
            "book_value_per_share": (
                "每股净资产是归母净资产除以总股本，"
                "表示每股对应的账面权益，本次用它把合理 PB 换算成每股合理价值。"
            ),
        },
    ),
    "pev_sensitivity": ModelGuide(
        display_name="P/EV",
        approach=(
            "保险公司的长期价值主要来自内含价值，"
            "适合用 P/EV 估算市场愿意支付的价格。"
        ),
        explanation=(
            "P/EV 衡量市场愿意为一元内含价值支付多少价格，"
            "适合寿险业务占比较高、内含价值披露稳定的公司。"
        ),
        input_labels={
            "ev_per_share": "每股内含价值",
            "pev_low": "保守 P/EV",
            "pev_mid": "中性 P/EV",
            "pev_high": "乐观 P/EV",
        },
        result_labels={
            "fair_price_low": "保守价值",
            "fair_price_mid": "中性价值",
            "fair_price_high": "乐观价值",
        },
        formula_legend={
            "V_i": "第 i 档每股合理价值",
            "EVPS": "每股内含价值",
            "P/EV_i": "第 i 档市价内含价值倍数",
        },
    ),
    "normalized_earnings_pe": ModelGuide(
        display_name="正常化 PE",
        approach=(
            "周期公司的当期利润容易受行业高低点影响，"
            "适合先把盈利拉回常态，再使用合理 PE。"
        ),
        explanation=(
            "正常化 PE 用常态盈利代替周期高点或低点利润，"
            "避免把单一年份的异常盈利直接外推。"
        ),
        input_labels={
            "normalized_eps": "正常化 EPS",
            "fair_pe_low": "保守合理 PE",
            "fair_pe_mid": "中性合理 PE",
            "fair_pe_high": "乐观合理 PE",
        },
        result_labels={
            "fair_price_low": "保守价值",
            "fair_price_mid": "中性价值",
            "fair_price_high": "乐观价值",
        },
        formula_legend={
            "P_i": "第 i 档每股合理价格",
            "EPS_{normalized}": "正常化每股收益",
            "PE_i": "第 i 档合理市盈率",
        },
    ),
    "gordon_reverse": ModelGuide(
        display_name="Gordon 反推",
        approach=(
            "分红稳定的成熟公司，可以用股息和永续增长估算价值，"
            "并反推当前价格隐含的增长预期。"
        ),
        explanation=(
            "Gordon 模型假设股息按固定速度长期增长，"
            "适合成熟稳定的分红企业。"
        ),
        input_labels={
            "dividend_current": "当期每股股息",
            "dividend_tax_rate": "股息税率",
            "required_return": "必要回报率",
            "growth": "长期增长",
            "current_price": "当前股价",
        },
        result_labels={
            "fair_value": "合理价值",
            "implied_growth": "隐含增长",
        },
        formula_legend={
            "V": "合理价值",
            "D_0": "当期每股股息",
            "t": "股息税率",
            "r": "必要回报率",
            "g": "长期增长率",
            "g_{implied}": "当前价格隐含增长率",
            "P": "当前股价",
        },
    ),
    "peg": ModelGuide(
        display_name="PEG",
        approach=(
            "仍有一定成长性的公司，适合把盈利增速和估值倍数放在一起比较。"
        ),
        explanation=(
            "PEG 用来判断盈利增速是否支撑当前估值。"
            "增速假设变化对结果影响很大。"
        ),
        input_labels={
            "eps": "每股收益",
            "growth_pct": "盈利增速",
            "current_price": "当前股价",
            "target_peg": "目标 PEG",
        },
        result_labels={
            "current_peg": "当前 PEG",
            "fair_pe": "合理 PE",
            "fair_price": "合理股价",
        },
        formula_legend={
            "PE_{fair}": "合理市盈率",
            "PEG_{target}": "目标 PEG",
            "g": "盈利增速",
            "V": "合理股价",
            "EPS": "每股收益",
        },
    ),
    "growth_scenario": ModelGuide(
        display_name="成长情景估值",
        approach=(
            "尚未形成稳定利润的高成长公司，"
            "适合用收入、股数和情景销售倍数估算价值。"
        ),
        explanation=(
            "该模型把公司收入换算为每股收入，并通过低中高三档销售倍数"
            "表达行业景气、竞争格局和盈利兑现的分歧。"
        ),
        input_labels={
            "revenue": "近四季收入",
            "equity_parent": "归母净资产",
            "book_value_per_share": "每股净资产",
            "fair_ps_low": "保守销售倍数",
            "fair_ps_mid": "中性销售倍数",
            "fair_ps_high": "乐观销售倍数",
        },
        result_labels={
            "fair_price_low": "保守价值",
            "fair_price_mid": "中性价值",
            "fair_price_high": "乐观价值",
        },
        formula_explanation=(
            "先用归母净资产除以每股净资产得到总股本，"
            "再把收入换算成每股收入，最后乘以对应销售倍数。"
        ),
        formula_legend={
            "SPS": "每股收入",
            "R": "近四季收入",
            "E": "归母净资产",
            "BPS": "每股净资产",
            "PS_i": "第 i 档销售倍数",
            "P_i": "第 i 档每股价值",
        },
    ),
    "distress_recovery": ModelGuide(
        display_name="困境回收估值",
        approach=(
            "存在持续经营或退市风险的公司，需要同时考虑继续经营与清算回收。"
        ),
        explanation=(
            "该模型按持续经营概率对账面净资产的经营价值和清算回收价值加权，"
            "结果对存活概率与回收率高度敏感。"
        ),
        input_labels={
            "book_value_per_share": "每股净资产",
            "survival_probability_low": "保守存活概率",
            "survival_probability_mid": "中性存活概率",
            "survival_probability_high": "乐观存活概率",
            "going_concern_pb": "持续经营 PB",
            "liquidation_recovery_pct": "清算回收率",
            "market_discount": "市场折价",
        },
        result_labels={
            "fair_price_low": "悲观回收价值",
            "fair_price_mid": "中性回收价值",
            "fair_price_high": "乐观回收价值",
        },
        formula_explanation=(
            "以存活概率加权持续经营价值与清算回收价值，"
            "再乘市场折价得到不同情景区间。"
        ),
        formula_legend={
            "V_i": "第 i 档回收价值",
            "BPS": "每股净资产",
            "p_i": "第 i 档存活概率",
            "PB_{going}": "持续经营市净率",
            "R": "清算回收率",
            "d": "市场折价",
        },
    ),
    "constituent_pb_harmonic": ModelGuide(
        display_name="成分 PB",
        approach=(
            "ETF 的估值取决于成分资产，适合用前十大成分的加权调和 PB 代表组合水平。"
        ),
        explanation=(
            "调和平均可以降低高 PB 成分被普通权重平均稀释的影响。"
        ),
        input_labels={"components": "前十大成分权重与 PB"},
        result_labels={
            "representative_pb": "代表 PB",
            "coverage_pct": "成分覆盖",
        },
        formula_legend={
            "PB_{top10}": "前十大成分代表 PB",
            "C": "前十大成分权重合计",
            "w_i": "第 i 个成分权重",
            "PB_i": "第 i 个成分 PB",
        },
    ),
    "nav_premium_discount": ModelGuide(
        display_name="NAV 折溢价",
        approach="ETF 交易价格可能高于或低于份额净值，需要比较市价与 NAV。",
        explanation="折溢价反映交易价格相对基金净值的偏离。",
        input_labels={"price": "ETF 市价", "nav": "份额净值"},
        result_labels={"premium_discount_pct": "折溢价率"},
        formula_legend={
            "premium": "折溢价率",
            "P": "ETF 市价",
            "NAV": "份额净值",
        },
    ),
    "index_percentile": ModelGuide(
        display_name="指数历史分位",
        approach="ETF 估值更适合与自身历史比较，而不是直接跨指数比较绝对倍数。",
        explanation="历史分位表示当前估值在自身历史样本中的相对位置。",
        input_labels={
            "current_value": "当前估值",
            "history": "历史估值序列",
        },
        result_labels={
            "percentile": "历史分位",
            "history_median": "历史中位数",
        },
        formula_legend={
            "p": "历史分位",
            "x_i": "第 i 个历史样本",
            "x": "当前估值",
            "N": "历史样本数",
        },
    ),
}
