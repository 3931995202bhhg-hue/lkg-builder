# lkg-builder — 文献知识图谱构建

**把一批论文编译成一张每条边都能回到原文的图。** 模型负责判断（哪些对象重要、怎么连、哪些别名是同一个），
脚本负责判断不能保证的部分：引用的原文是否真的在你说的那个段落里、关系类型和方向是否合法、合并是否有原文依据。

针对的正是题面点名的失败模式：**把共现当关系、把相似字符串当同一实体、把"证据"写成整段话**。
每一道闸门都是机械的——要么在真实文本上通过，要么告诉你改哪里。

## 接口（7 条命令）

```bash
S=scripts/cli.py; W=/app/work; O=/app/output

python $S ingest --input /input --out $W/corpus.json --case-id "$CASE_ID"   # 1. 归一化语料
python $S paragraphs --corpus $W/corpus.json --outline                      # 2. 浏览段落
python $S find --corpus $W/corpus.json --query "outperformed the polyamide membrane"
python $S candidates --corpus $W/corpus.json --out $W/claims.json           # 3. 逐段起草（低置信）
python $S check --corpus $W/corpus.json --claims $W/claims.json             # 4. 快速修错
python $S build --corpus $W/corpus.json --claims $W/claims.json --out $O --case /input/case.json
python $S run   --input /input --out $O                                     # 6. 没预算时的保底
```

`candidates` 不是结果：它扫**每一个段落**，按模式提出比较、数值、`X synthesized from Y`、数据集、
论文自述的方法、`全称（缩写）`，全部标 `confidence: low`。选手要删掉站不住的、改对类型、
补上模式看不见的关系（`supports`/`contradicts`/`part_of`/`same_as`）。先有广度再收紧，
比从空文件手写更容易在预算内做完整。

**完整性下限**（`result.json.coverage` 会直接报）：≥20 个已核验节点、≥15 条边且至少 3 种关系、
引用段落 ≥40%、≥3 个查询、跨篇合并与"不得合并"各 ≥1 组。

`build` 产出 `result.json`、`graph.json`、`graph-jsonld.json`、`nodes.csv`、`edges.csv`、
`graph.graphml`、`queries.json`、`validation.json` 和 `figures/*.png`。

清单声明的入口是 `python src/reproduce.py`：等价于 `run --input /input --out /app/output`，
不需要任何参数；评测端若直接跑入口，走的就是这一条。

## 一张图，四条判据

| 题面要求 | 机制 | 可复核位置 |
|---|---|---|
| **抽得准** 实体是论文里真出现的对象 | 引文必须逐字命中段落（`E001`）；标签须由自身证据支撑（`E204`）；metric 的数值必须出现在引文里（`E205`） | `result.json.entities[].evidence` |
| **连得对** 关系类型/方向/条件与原文一致 | 13 类受控关系 + 合法头尾类型（`E302`）；比较类关系若引文无比较措辞则告警（`W301`）；推断边单独标记 `evidence_type: inference` | `references/relation-vocabulary.json`、`result.json.relations` |
| **对得齐** 别名合并有据，不同对象不合并 | 合并必须引用"确实使用了该别名"的段落（`E401/E402`）；相似但未处理的一对会告警（`W402`）；不同样品/条件必须写 `non_merges` 并说明理由 | `result.json.merges`、`non_merges` |
| **查得到、回得去** 查询可真跑，节点边可回溯 | 每次 build 至少执行 3 个查询；每个结果带段落 id 与引文；无结果要写 `no_result` 及原因 | `result.json.queries`、`figures/query-*.png` |

冲突不替作者裁决：同一主体在不同论文报了不同数值（例如 99.4% @500 ppm 与 98.9% @1000 ppm），
两条证据各自保留、条件各自记下，写进 `conflicts`，并由 `queries` 的 `conflicts` 查询返回。

## 示例（可重跑）

`examples/min-call/` 是一个**合成的两篇论文**小语料（不是平台正式案例，数值是编的），
用来演示输入形状与完整流程：

```bash
python scripts/cli.py run --input examples/min-call --out work/example-out
python scripts/selftest.py work/corpus.json examples/min-call/claims.json work/example-out
```

示例结果：10 个节点、9 条边、3 个跨篇节点、1 次有据合并、2 组"不得合并"、1 个保留的冲突，
3/3 查询执行成功，`selftest` 通过（两次构建 id 一致，24 段证据逐一重定位到原偏移）。

## 确定性

节点 id 是 `node:<type>:<sha256(type∥归一化标签)>` 的内容寻址：重复运行、追加论文都不会改号。
`scripts/selftest.py` 用"构建两次比对 id 与偏移"来证明这一点，而不是声称。

## 诚实边界

- 技能不替你读：覆盖是**图的范围**，不是全文；没读的段落仍在 `limits` 里说明。
- 证据为真 ≠ 结论为真：逐字命中只证明论文这样写。
- 段落 id 是组织方的 JATS id，本技能**不编造 PDF 页码**。
- 公式/上下标是线性化文本；依赖精确公式的结论标为推断或略去。
- 无图像像素、补充材料、底层数据；图上才能读到的数值不猜。
- 通用术语（"graphene oxide membrane"）不等于同一对象；默认不合并。

详见 `references/limits.md`、`references/failures.md`。

## 目录

```
SKILL.md                     技能说明（何时触发、六条命令、闸门规则、异常处置）
scripts/cli.py               入口：ingest | paragraphs | find | check | build | query | run | audit
scripts/lkg/                 ingest / graph / query / render / report / autoclaim / common
scripts/selftest.py          确定性 + 证据偏移可复现
scripts/validate_schema.py   result.json 对 templates/result.schema.json 校验（自带校验器）
references/                  字段字典、关系受控词表、抽取规则、失败矩阵、边界、增量更新
templates/                   result schema + claims 模板
examples/min-call/           合成两篇论文的最小可运行示例
environment/resources.yaml   资源与运行时声明
```

## 许可

代码与文档 MIT。示例语料为合成内容，可自由再分发。
