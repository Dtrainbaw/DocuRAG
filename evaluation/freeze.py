"""Run only to create a NEW benchmark revision, not during scoring."""
import inspect
import itertools
import json
import shutil
import statistics
import sys
import textwrap
from pathlib import Path
from app.ingestion import digest

assert sys.version_info[:3] == (3, 12, 14)
modules = {itertools:"accumulate chain combinations combinations_with_replacement compress count cycle dropwhile filterfalse groupby islice pairwise permutations product repeat starmap takewhile tee zip_longest",
           textwrap:"dedent indent fill wrap shorten",
           statistics:"mean fmean geometric_mean harmonic_mean median median_low median_high mode multimode pstdev stdev variance pvariance quantiles"}
docs = {}
for module,names in modules.items():
    name = module.__name__+".md"
    parts = ["# Python 3.12.14 · "+module.__name__]
    for symbol in names.split():
        body = inspect.getdoc(getattr(module,symbol))
        parts.append(f"## {symbol}\n\n{body}")
        docs[symbol] = (name, body)
    Path("data/documents",name).write_bytes(("\n\n".join(parts)+"\n").encode())

# Each anchor is an original source span, independent of chunk boundaries.
specs = [
("term","pairwise 如何组织相邻元素？","pairwise|overlapping pairs","输出重叠的相邻二元组。"),
("semantic","Which iterator repeats its entire input sequence indefinitely?","cycle|repeat the sequence indefinitely","cycle"),
("parameter","repeat 没传 times 会怎样？","repeat|returns the object endlessly","无限重复。"),
("distractor","要按 selector 的真假保留元素，选 compress 还是 filterfalse？","compress|corresponding to true selector elements","compress"),
("semantic","如何从几个序列得到等价于嵌套循环的笛卡尔积？","product|Cartesian product of input iterables","product"),
("term","starmap accepts what kind of function arguments?","starmap|an argument tuple","参数元组。"),
("parameter","count 的默认起点和步长是多少？","count|firstval=0, step=1","0 和 1。"),
("semantic","I need independent cursors over one iterable. Which function returns them?","tee|tuple of n independent iterators","tee"),
("multi","dropwhile 和 takewhile 在谓词首次失效后分别如何处理？","dropwhile|Afterwards, return every element;takewhile|as long as the predicate evaluates to true","前者返回余下元素，后者停止。"),
("term","groupby 的分组键需要相邻吗？","groupby|consecutive keys and groups","连续的键形成一组。"),
("parameter","filterfalse(function=None) 保留哪些元素？","filterfalse|return the items that are false","假值元素。"),
("distractor","Which combination generator permits the same input item to recur?","combinations_with_replacement|allowing individual elements to have successive repeats","combinations_with_replacement"),
("semantic","如何去除多行文本各行共有的前导空白？","dedent|Remove any common leading whitespace","dedent"),
("parameter","indent 有 predicate 时哪些行获得前缀？","indent|predicate(line)' is True","谓词为真的行。"),
("multi","wrap 和 fill 的返回类型有什么区别？","wrap|returning a list of wrapped lines;fill|returning a new string","wrap 返回列表，fill 返回字符串。"),
("term","shorten 截短文本前怎么处理空白？","shorten|whitespace collapsed","折叠空白。"),
("semantic","How do I split a paragraph into a list constrained by line width?","wrap|returning a list of wrapped lines","wrap"),
("distractor","Which mean always converts inputs to float?","fmean|Convert data to floats and compute the arithmetic mean","fmean"),
("parameter","geometric_mean 对含零的数据抛什么异常？","geometric_mean|Raises a StatisticsError if the input dataset is empty, if it contains a zero","StatisticsError"),
("semantic","Which average is suitable for rates such as speeds?","harmonic_mean|averaging ratios or rates","harmonic_mean"),
("multi","Even sample size: how do median_low and median_high choose between the central observations?","median_low|smaller of the two middle values;median_high|larger of the two middle values","分别选择较小值和较大值。"),
("parameter","quantiles 的 n 默认是多少？","quantiles|4 for quartiles (the default)","4"),
("term","pstdev 是哪个量的平方根？","pstdev|square root of the population variance","总体方差。"),
("parameter","variance 至少需要几个值？","variance|at least two values","两个。"),
("distractor","When several values tie, which API returns a list of modes?","multimode|more than one result if there are multiple modes","multimode"),
("multi","样本方差和总体方差可分别通过哪个参数提供预计算均值？","variance|optional argument xbar;pvariance|optional argument mu","xbar 与 mu。"),
("semantic","How can I produce a running total?","accumulate|series of accumulated sums","accumulate"),
("absent","pairwise 的 SIMD 加速倍数是多少？","","资料未给出。"),
("absent","哪个 HTTP 端点提供在线分位数服务？","","资料未给出。"),
("absent","textwrap 的 GPU 显存需求是多少？","","资料未给出。")]
items = []
for i,(category,q,anchors,answer) in enumerate(specs,1):
    evidence = []
    for item in filter(None, anchors.split(";")):
        section,quote = item.split("|")
        name,body = docs[section]
        import re
        found = re.search(re.escape(quote).replace(r"\ ", r"\s+"), body)
        assert found, (section,quote)
        quote = found.group()
        evidence.append(dict(source=name, section=section, quote=quote))
    items.append(dict(question_id=f"q{i:02}",question=q,category=category,expected_answer=answer,
                      answerable=bool(evidence),relevant_evidence=evidence,
                      split="holdout" if i%3==0 else "dev"))
out = Path("data/eval")
(out/"questions.json").write_text(json.dumps(items,ensure_ascii=False,indent=2),"utf8")
config = dict(size=420,overlap=50,pool=16,k=10,rrf_constant=60,budget=4000,
              comparisons={"fixed":["hybrid"],"section":["dense","sparse","hybrid","rerank"]})
(out/"config.json").write_text(json.dumps(config,indent=2),"utf8")
files = [*Path("data/documents").glob("*.md"),out/"questions.json",out/"config.json"]
(out/"manifest.json").write_text(json.dumps({p.as_posix():digest(p.read_bytes()) for p in files},indent=2),"utf8")


