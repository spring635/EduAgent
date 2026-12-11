from __future__ import annotations

from app.schemas.personalized_rag import (
    AssessmentDimension,
    Difficulty,
    KnowledgeTag,
    LearnerSegment,
    QuestionType,
    ResourceSource,
    RagAssessment,
    RagAssessmentItem,
    RagCommonError,
    RagHandout,
    RagHandoutChapter,
    RagLearningPath,
    RagLearningPathNode,
    RagPracticeGuide,
    RagPracticeStep,
    RagResourcePackage,
    RagResourceSources,
    RagTroubleshootingItem,
)


PERSONA_ANCHORS: dict[LearnerSegment, frozenset[str]] = {
    "beginner": frozenset({"分步", "最小 Demo", "直观", "观察"}),
    "backend_developer": frozenset({"FastAPI", "/ask", "接口", "日志", "部署"}),
    "knowledge_operator": frozenset(
        {"文档准入", "责任人", "验收", "权限边界", "运营"}
    ),
}


def build_catalog_package(
    learner_segment: LearnerSegment,
    *,
    resource_source: ResourceSource,
) -> RagResourcePackage:
    builders = {
        "beginner": _build_beginner_package,
        "backend_developer": _build_backend_package,
        "knowledge_operator": _build_operator_package,
    }
    package = builders[learner_segment](resource_source)
    payload = package.model_dump(mode="json")
    payload["handout"]["learning_objectives"] = list(
        dict.fromkeys(
            objective
            for chapter in package.handout.chapters
            for objective in chapter.learning_objectives
        )
    )
    return RagResourcePackage.model_validate(payload)


def _sources(source: ResourceSource) -> RagResourceSources:
    return RagResourceSources(
        handout=source,
        practice=source,
        assessment=source,
        learning_path=source,
    )


def _build_beginner_package(source: ResourceSource) -> RagResourcePackage:
    handout = RagHandout(
        learner_segment="beginner",
        resource_source=source,
        title="零基础学生：从直观流程到最小 RAG Demo",
        summary=(
            "用校园 FAQ 和便签盒类比拆开 RAG 的八个关键步骤，"
            "再按观察清单跑通一个能人工核对的最小 Demo。"
        ),
        learning_objectives=[
            "用直观语言说清文档、分块、检索和回答生成的分工",
            "按分步说明跑通最小 Demo 并保存每一步的观察结果",
            "根据原文和来源展示判断一次回答是否值得信任",
        ],
        chapters=[
            RagHandoutChapter(
                chapter_id="beginner-rag-map",
                title="先看全貌：RAG 像会查便签的答题助手",
                learning_objectives=[
                    "指出 RAG 与直接让模型回答的区别",
                    "按顺序说出准备资料、检索和生成三个阶段",
                ],
                knowledge_tags=["rag_overview"],
                explanation=(
                    "把一份校园手册想成装满便签的盒子。普通聊天只依靠模型已有经验，"
                    "RAG 则先根据问题从便签盒中找出相关内容，再把找到的内容交给模型组织回答。"
                    "这里的关键不是让模型记住整本手册，而是让它在回答前先查资料。\n\n"
                    "学习时要把流程拆开观察：资料有没有进入系统、候选内容是否相关、"
                    "提示词有没有带上候选内容、答案是否忠于原文。只看最后一句话很流畅，"
                    "不能证明前面的检索正确。"
                ),
                worked_example=(
                    "校园 FAQ 中写着图书馆周末开放时间。学生询问周日几点闭馆时，"
                    "先看到含开放时间的候选便签，再看到根据便签生成的回答。"
                ),
                common_misunderstandings=[
                    "认为 RAG 会自动保证所有回答正确",
                    "把检索候选内容和最终答案当成同一个步骤",
                ],
                checkpoint="画出问题、便签候选和答案之间的三段箭头，并口头解释每段作用。",
            ),
            RagHandoutChapter(
                chapter_id="beginner-document-loading",
                title="装入资料：先确认系统看见了文档",
                learning_objectives=[
                    "说明文档加载的输入和可观察结果",
                    "识别文件为空、格式不支持等基础问题",
                ],
                knowledge_tags=["document_loading"],
                explanation=(
                    "文档加载就是把文件中的可读文字交给后续步骤。像把纸质便签放进盒子前，"
                    "要先确认便签确实存在、文字清楚，并且没有拿错版本。文件名出现并不等于"
                    "正文已经成功读取，所以需要查看加载条目和文字预览。\n\n"
                    "零基础练习只使用一份短文本或 Markdown 文件。记录文件名、标题和一条"
                    "人工已知的事实，后面每一步都用这条事实核对，避免同时处理太多变量。"
                ),
                worked_example=(
                    "加载一页校园网报修说明，预览中应看到报修入口和处理时段；"
                    "若预览为空，就先解决加载问题而不是继续提问。"
                ),
                common_misunderstandings=[
                    "看到上传成功提示就认定正文已被读取",
                    "一开始放入很多不同版本的文档导致无法核对",
                ],
                checkpoint="在加载预览中找出一条原文事实，并与本地文件逐字核对关键内容。",
            ),
            RagHandoutChapter(
                chapter_id="beginner-text-chunking",
                title="切成小段：让每张便签只讲一件事",
                learning_objectives=[
                    "解释为什么长文档要切成较小文本段",
                    "用标题和语义完整性判断一个分块是否易读",
                ],
                knowledge_tags=["text_chunking"],
                explanation=(
                    "整本手册太长，系统很难每次都完整比较，因此会把正文切成若干文本块。"
                    "可以把它理解为把长说明抄到多张便签上：每张便签应围绕一个主题，"
                    "同时保留理解这段话所需的上下文。\n\n"
                    "块太短会把条件和结论拆开，块太长又会混入无关信息。初学者先观察标题边界、"
                    "段落是否被截断以及关键条件是否仍和结论放在一起，不需要在本阶段实现切片算法。"
                ),
                worked_example=(
                    "校园请假制度中，申请步骤和截止时间应保留在同一相关段落；"
                    "若只留下“提交申请”而丢掉截止时间，检索后的回答就可能不完整。"
                ),
                common_misunderstandings=[
                    "认为块越短检索一定越准确",
                    "只数文字长度而不检查一句话是否被切断",
                ],
                checkpoint="比较两个不同切法，指出哪一个保留了完整条件和结论，并说明理由。",
            ),
            RagHandoutChapter(
                chapter_id="beginner-vector-embedding",
                title="变成可比较的表示：理解向量嵌入的用途",
                learning_objectives=[
                    "用相似便签的类比解释向量嵌入",
                    "区分语义相近与答案正确",
                ],
                knowledge_tags=["vector_embedding"],
                explanation=(
                    "向量嵌入把问题和文本块转换成可比较的数字表示。无需手算这些数字，"
                    "只要理解它像给每张便签标出在“主题地图”中的位置：谈论相近事情的便签"
                    "通常位置较近，系统据此寻找候选内容。\n\n"
                    "相近只说明内容可能相关，不说明它一定是正确答案。年份不同的两份制度可能"
                    "语义很像，因此候选内容还要结合版本、原文和问题条件人工核对。"
                ),
                worked_example=(
                    "问题写“校园卡丢失怎么办”，文档写“学生证件遗失处理”，"
                    "即使词语不完全一样，语义表示仍可能把相关段落找出来。"
                ),
                common_misunderstandings=[
                    "把向量嵌入理解成自动生成答案",
                    "认为相似度高就不必查看原文",
                ],
                checkpoint="给出两个用词不同但意思相近的问题，解释为什么它们可能找到同一段。",
            ),
            RagHandoutChapter(
                chapter_id="beginner-retrieval",
                title="找到候选：观察命中、漏检和空结果",
                learning_objectives=[
                    "检查候选文本是否真正回答问题",
                    "区分命中、漏检和空检索三种现象",
                ],
                knowledge_tags=["retrieval"],
                explanation=(
                    "检索会从许多便签中返回少量候选内容。先读候选，不急着看最终答案："
                    "它是否来自目标文档、是否包含问题需要的条件、是否混入旧版本，"
                    "这些观察决定后续回答有没有可靠材料。\n\n"
                    "空结果不是系统崩溃的同义词，它可能表示资料里没有相关内容，也可能是问题"
                    "写得太含糊或加载失败。初学者用同一条已知事实设计命中问题和无答案问题，"
                    "比较两次候选结果。"
                ),
                worked_example=(
                    "先问校园网报修入口，应命中说明；再问文档中没有的宿舍门禁密码，"
                    "预期看到空结果或明确无法回答，而不是编造一个密码。"
                ),
                common_misunderstandings=[
                    "只要返回了候选就认为检索成功",
                    "遇到空结果就反复点击而不检查文档和问题",
                ],
                checkpoint="保存一次相关候选和一次空结果，分别写出你的判断依据。",
            ),
            RagHandoutChapter(
                chapter_id="beginner-prompt-answer",
                title="把材料交给模型：提示词组装与答案生成",
                learning_objectives=[
                    "指出提示词中的问题、候选内容和回答要求",
                    "检查答案是否超出候选内容",
                ],
                knowledge_tags=["prompt_assembly", "answer_generation"],
                explanation=(
                    "提示词组装像把问题卡、候选便签和答题规则一起放到桌面上。模型根据这组输入"
                    "生成自然语言答案。规则应明确要求基于提供内容回答，并在内容不足时诚实说明，"
                    "但本阶段不建设后续知识不足判定能力。\n\n"
                    "答案生成只负责组织文字，不会自动修复错误候选。核对时标出答案中的每个关键"
                    "事实，回到候选内容和原文寻找对应表达；找不到依据的句子应记录为风险。"
                ),
                worked_example=(
                    "校园 FAQ 候选只写“工作日处理”，答案却增加“24 小时内完成”，"
                    "学生应指出新增时限没有出现在候选或原文中。"
                ),
                common_misunderstandings=[
                    "认为提示词写得详细就能弥补错误资料",
                    "因为答案语气肯定就忽略原文核对",
                ],
                checkpoint="用不同颜色标出提示词中的问题、候选和规则，再圈出答案的关键事实。",
            ),
            RagHandoutChapter(
                chapter_id="beginner-source-evaluation",
                title="展示来源并评估：让回答可以人工复核",
                learning_objectives=[
                    "说明来源展示对复核的价值",
                    "用正确性、相关性和完整性检查回答",
                ],
                knowledge_tags=["source_attribution_display", "effect_evaluation"],
                explanation=(
                    "学习产品可以把答案依赖的文档名称或相关段落展示给用户，帮助用户回到资料核对。"
                    "这里讲的是产品展示主题，不创建 citation、chunk 或检索证据字段。"
                    "如果界面没有真实来源数据，就不能临时编一个来源名称。\n\n"
                    "初学评估采用观察表：候选是否相关、答案是否与原文一致、关键条件是否完整、"
                    "无答案问题是否保持克制。每项记录事实和判断，不输出没有测量依据的精准百分比。"
                ),
                worked_example=(
                    "查看校园网回答旁展示的文档标题，再打开原文件核对入口地址；"
                    "若界面只写“来源 1”且无法对应真实资料，就标记为不可复核。"
                ),
                common_misunderstandings=[
                    "把看起来像来源的文本当成真实来源",
                    "用一次成功回答推断整个系统始终准确",
                ],
                checkpoint="完成一张四项观察表，每项都写出看到的现象而不是只写好或不好。",
            ),
            RagHandoutChapter(
                chapter_id="beginner-minimum-demo",
                title="结业任务：分步跑通可观察的最小 Demo",
                learning_objectives=[
                    "串联八个主题完成一次最小流程",
                    "根据观察记录定位问题发生在哪一步",
                ],
                knowledge_tags=["document_loading", "retrieval", "effect_evaluation"],
                explanation=(
                    "结业任务不追求复杂代码，而是要求每一步都能观察。准备一份短文档和两个问题，"
                    "记录加载预览、文本块、候选内容、组装输入、答案以及来源展示。"
                    "像沿着便签流转路线逐站打勾，缺少一站就不能宣称最小 Demo 已跑通。\n\n"
                    "遇到错误时从最早出现异常的步骤开始排查：正文为空先修加载，块被截断先调整资料，"
                    "候选无关再检查问题，候选正确而回答错误才进入提示词与生成检查。"
                ),
                worked_example=(
                    "学生用校园活动须知完成一个命中问题和一个无答案问题，"
                    "提交六张观察记录并说明两种结果为何不同。"
                ),
                common_misunderstandings=[
                    "只提交最终回答截图就声称完成 Demo",
                    "从最后一步开始盲目重试而不检查前序观察",
                ],
                checkpoint="让同伴按你的记录复现一次流程；若对方无法判断任一步输入输出，就补充记录。",
            ),
        ],
    )
    practice = RagPracticeGuide(
        learner_segment="beginner",
        resource_source=source,
        title="校园 FAQ 最小 RAG 分步观察练习",
        objective="不修改核心代码，按顺序观察文档进入、候选检索、答案生成和人工核对。",
        prerequisites=[
            "能够打开项目提供的本地示例",
            "准备一份不含敏感信息且不超过两页的校园 FAQ",
        ],
        steps=[
            RagPracticeStep(step_id="b-prepare", title="准备已知事实", instruction="在 FAQ 中圈出一条可人工核对的规则，并写出命中问题和无答案问题。", expected_observation="得到一条原文事实和两个不同预期的问题。"),
            RagPracticeStep(step_id="b-load", title="观察文档加载", instruction="加载 FAQ，检查预览是否含文件标题和已知事实。", expected_observation="预览文字与本地文件中的关键事实一致。"),
            RagPracticeStep(step_id="b-chunks", title="观察文本小段", instruction="查看已知事实所在文本段，确认条件和结论没有被拆散。", expected_observation="目标文本段可以独立读懂且没有混入无关主题。"),
            RagPracticeStep(step_id="b-retrieve", title="比较两次检索", instruction="依次输入命中问题和无答案问题，分别保存候选内容。", expected_observation="命中问题返回相关候选，无答案问题没有伪造候选。"),
            RagPracticeStep(step_id="b-answer", title="核对答案和来源展示", instruction="对照候选、答案和原文，记录每个关键事实是否一致。", expected_observation="形成三方对照，来源展示只记录界面真实存在的信息。"),
            RagPracticeStep(step_id="b-evaluate", title="完成观察清单", instruction="按相关性、正确性、完整性和空结果表现写出观察结论。", expected_observation="每项结论都有对应现象，不包含虚构百分比。"),
        ],
        expected_deliverables=[
            "两个问题及预期结果说明",
            "六步观察记录",
            "候选、答案、原文三方核对表",
        ],
        validation_criteria=[
            "每一步都有输入、可观察输出和判断",
            "命中问题的关键事实可回到原文核对",
            "无答案问题没有被描述为成功命中",
        ],
        common_errors=[
            RagCommonError(symptom="加载预览为空", likely_cause="文件格式不支持、路径错误或正文为空"),
            RagCommonError(symptom="候选有内容但与问题无关", likely_cause="问题过于宽泛或目标事实所在文本段不完整"),
        ],
        troubleshooting=[
            RagTroubleshootingItem(check="在加载预览中搜索已知事实", action="若搜索不到，换成纯文本短文件并重新加载", expected_result="预览出现与原文一致的事实"),
            RagTroubleshootingItem(check="逐字比较问题与候选中的主题条件", action="缩小问题范围并检查目标文本段是否保留条件", expected_result="相关候选排在无关内容之前或明确为空"),
        ],
        knowledge_tags=list(COMMON_BEGINNER_TAGS),
    )
    assessment = RagAssessment(
        learner_segment="beginner",
        resource_source=source,
        title="零基础 RAG 四维观察评估",
        items=[
            _item("beginner", source, "b-concept", "short_answer", "为什么最小 RAG Demo 要先检索资料再生成答案？请用便签盒类比说明。", "检索先从资料中找到与问题相关的候选便签，答案生成再基于候选组织回答，这样才能回到原文核对。", "检查是否理解先检索、后生成的顺序和两个阶段的边界。", "concept_understanding", ["rag_overview", "retrieval", "answer_generation"], "foundational", "能够用直观语言解释先检索后生成"),
            _item("beginner", source, "b-config", "scenario", "为最小 Demo 选择文档加载步骤时，应先确认哪三项可观察结果，为什么？", "先确认文件名与版本、加载预览中的已知事实，以及目标文本段是否保留完整条件。", "检查能否选择适合零基础最小 Demo 的加载与核对步骤。", "implementation_configuration", ["document_loading", "text_chunking"], "foundational", "能够按分步清单配置最小资料集"),
            _item("beginner", source, "b-trouble", "scenario", "候选内容为空时，请按先后顺序写出至少三项检查。", "先查加载预览，再查目标文本段，最后调整问题并重新观察。", "检查是否从上游步骤开始排查空检索。", "troubleshooting", ["document_loading", "retrieval"], "foundational", "能够定位空结果最早出现的步骤"),
            _item("beginner", source, "b-evaluate", "short_answer", "怎样判断检索回来的便签是否真正回答了问题？请写出可观察依据。", "对照问题中的对象、条件和所需事实，检查候选便签是否来自正确资料并保留完整条件。", "检查是否用问题与候选的实际内容判断检索相关性。", "effect_evaluation", ["retrieval", "effect_evaluation"], "foundational", "能够依据观察记录判断检索相关性"),
            _item("beginner", source, "b-concept-chunk", "short_answer", "如果把一整篇长文当成一张超长便签，最小 Demo 的检索和核对会受到什么影响？", "过长文本块会混入无关主题、占用更多输入空间，还会让学习者难以看出答案究竟依据哪句原文。", "检查是否理解分块长度与检索噪声、人工核对之间的关系。", "concept_understanding", ["text_chunking", "retrieval"], "foundational", "能够用便签类比说明分块过长的影响", score=12),
            _item("beginner", source, "b-config-questions", "configuration", "为四个测试问题配置最小 Demo 操作顺序：两个可命中、一个无答案、一个条件不完整。", "先写出每题预期，再依次加载资料、查看分块、保存候选、生成答案，最后对照原文与来源展示记录结论。", "检查能否把四类预期结果放进可复现的操作顺序。", "implementation_configuration", ["document_loading", "prompt_assembly", "source_attribution_display"], "foundational", "能够为四问验收配置分步操作顺序", score=12),
            _item("beginner", source, "b-trouble-conflict", "scenario", "最小 Demo 的答案与原资料冲突时，应按什么顺序查找问题？", "先确认加载的是正确版本，再对照候选便签与原文；候选正确时再检查提示词输入和生成答案是否加入了无依据内容。", "检查是否用原文、候选和答案逐步定位冲突。", "troubleshooting", ["retrieval", "prompt_assembly", "answer_generation"], "foundational", "能够按证据链排查答案与资料冲突", score=12),
            _item("beginner", source, "b-evaluate-grounding", "short_answer", "怎样判断最终答案没有说出资料中不存在的结论？", "把答案的每个关键事实逐项对照候选便签和原文；无法找到依据的结论标为超出资料，无答案问题应明确表示不知道。", "检查是否通过来源展示和原文核对答案忠实性。", "effect_evaluation", ["answer_generation", "source_attribution_display", "effect_evaluation"], "foundational", "能够完成不含虚构结论的四问验收", score=12),
        ],
    )
    path = RagLearningPath(
        learner_segment="beginner",
        resource_source=source,
        current_node_id="b-map",
        next_recommendation="先画流程图并完成命中与空结果观察，再进入结业核对。",
        nodes=[
            _node("b-map", "建立便签流程图", "用直观图解释文档、检索和回答。", ["rag_overview"], "一张三阶段流程图", "同伴能根据图说出每个阶段的输入输出。", 30, "b-observe"),
            _node("b-observe", "准备小资料集", "准备三份短资料并标出可人工核对的已知事实。", ["document_loading", "text_chunking"], "三份资料与已知事实清单", "每份资料均有可读预览、明确版本和一条已知事实。", 45, "b-check"),
            _node("b-check", "跟随步骤跑通", "按加载、分块、检索、提示组装和生成顺序保存现象。", ["vector_embedding", "retrieval", "prompt_assembly", "answer_generation"], "最小 Demo 分步运行记录", "一个命中问题的每个步骤都有可观察输出。", 90, "b-finish"),
            _node("b-finish", "观察并排错", "对照原文、候选、答案与来源展示，说明一次故障的排查顺序。", ["retrieval", "source_attribution_display"], "三方核对表与排错卡", "每个关键事实都有核对结论，且排查从最早异常步骤开始。", 45, "b-acceptance"),
            _node("b-acceptance", "完成四问验收", "用两个命中问题、一个无答案问题和一个条件不完整问题完成零基础收尾验收。", ["source_attribution_display", "effect_evaluation"], "四问验收表与五分钟最小 Demo 讲解", "四题均保留预期、候选、答案、来源和人工结论，不把未知信息说成已验证。", 60, None),
        ],
    )
    return RagResourcePackage(
        handout=handout,
        practice_guides=[practice],
        assessment=assessment,
        learning_path=path,
        sources=_sources(source),
    )


COMMON_BEGINNER_TAGS = (
    "document_loading",
    "text_chunking",
    "vector_embedding",
    "retrieval",
    "prompt_assembly",
    "answer_generation",
    "source_attribution_display",
    "effect_evaluation",
)


def _build_backend_package(source: ResourceSource) -> RagResourcePackage:
    handout = RagHandout(
        learner_segment="backend_developer",
        resource_source=source,
        title="Python/后端开发者：可调试、可测试、可部署的 RAG API",
        summary="围绕 FastAPI /ask 接口契约，完成加载、检索、生成、日志、评估与部署取舍。",
        learning_objectives=[
            "实现边界明确的 RAG /ask 接口并保持结构化错误语义",
            "用日志、故障注入和回归用例排查检索与生成链路",
            "形成可部署、可交接且能解释工程取舍的服务基线",
        ],
        chapters=_backend_chapters(),
    )
    practice = RagPracticeGuide(
        learner_segment="backend_developer",
        resource_source=source,
        title="实现带可观测性的 FastAPI RAG /ask 服务",
        objective="交付一个具备接口契约、失败处理、日志和离线验收用例的 RAG API。",
        prerequisites=["能够编写 FastAPI 路由和 pytest", "理解 HTTP 状态码与依赖注入"],
        steps=[
            RagPracticeStep(step_id="d-contract", title="冻结 /ask 接口契约", instruction="定义请求、成功响应、空检索响应和内部失败响应，不在路由中泄漏 Provider 细节。", expected_observation="契约示例能区分正常、无候选和服务失败。"),
            RagPracticeStep(step_id="d-loader", title="实现加载与切分适配器", instruction="建立 loader 与 splitter 边界，记录文档数、文本段数和拒绝原因。", expected_observation="同一测试文档产生稳定的文本段数量和可追踪日志。"),
            RagPracticeStep(step_id="d-retriever", title="接入嵌入与检索接口", instruction="封装 embedding 和 retriever 协议，记录 Top-K、耗时和空结果，不记录敏感正文。", expected_observation="检索层可以独立测试命中、空结果和异常。"),
            RagPracticeStep(step_id="d-prompt", title="组装受限提示词", instruction="把问题和候选内容组装为固定输入，并验证输出 Schema 失败会进入显式错误或回退。", expected_observation="结构错误不会被当成成功答案返回。"),
            RagPracticeStep(step_id="d-route", title="完成 FastAPI 路由", instruction="在 /ask 串联依赖并映射领域错误，设置超时边界和请求标识。", expected_observation="成功与失败响应符合冻结的 API 契约。"),
            RagPracticeStep(step_id="d-tests", title="注入故障并评估", instruction="编写命中、空检索、超时、无效输出和来源展示五类测试。", expected_observation="每类故障都有稳定断言和可定位日志。"),
            RagPracticeStep(step_id="d-deploy", title="容器化与交接", instruction="配置健康检查、环境变量清单和回滚步骤，执行一次本地部署演练。", expected_observation="新环境按文档启动并通过健康检查与冒烟请求。"),
        ],
        expected_deliverables=["OpenAPI /ask 契约", "可运行的 API 实现", "失败注入测试集", "部署与回滚说明"],
        validation_criteria=["接口测试覆盖成功、空结果、超时和结构错误", "日志能按请求标识定位检索与生成耗时", "部署文档不包含明文密钥"],
        common_errors=[
            RagCommonError(symptom="接口返回 200 但答案对象缺字段", likely_cause="Provider 输出没有经过最终 Schema 校验"),
            RagCommonError(symptom="超时后请求仍占用工作线程", likely_cause="只在路由层设置超时而下游调用没有取消边界"),
        ],
        troubleshooting=[
            RagTroubleshootingItem(check="按请求标识比较 loader、retriever 和 generator 日志", action="找到首个耗时或输出异常的边界并单独复现", expected_result="故障能稳定定位到一个适配器"),
            RagTroubleshootingItem(check="运行空检索与无效 Schema 测试", action="核对领域错误到 HTTP 响应的映射", expected_result="两类失败不会被包装成正常答案"),
        ],
        knowledge_tags=[*COMMON_BEGINNER_TAGS, "service_deployment"],
    )
    assessment = RagAssessment(
        learner_segment="backend_developer",
        resource_source=source,
        title="后端 RAG 工程四维评估",
        items=[
            _item("backend_developer", source, "d-concept", "scenario", "在 FastAPI /ask 调用链中，请解释 Retriever 与 Generator 的接口边界，以及为什么不应把两者合成一个不可观测步骤。", "Retriever 输入查询并返回有序候选与检索状态；Generator 只接收已校验问题和候选并返回结构化答案。分开后可独立测试空检索、生成失败和忠实性。", "检查是否理解检索与生成的领域契约和错误边界。", "concept_understanding", ["retrieval", "prompt_assembly", "answer_generation"], "intermediate", "能够定义可测试的检索与生成接口边界"),
            _item("backend_developer", source, "d-config", "configuration", "请定义 loader 输出 DTO 的必填字段和失败语义，使分块与日志层可以稳定消费。", "DTO 至少包含稳定文档标识、可读正文、版本或来源元数据，并显式表达空文件、编码异常和不支持格式；不能用空字符串代替失败。", "检查是否把加载输出与解析失败定义为稳定工程契约。", "implementation_configuration", ["document_loading", "service_deployment"], "intermediate", "能够定义可跟踪的 loader 输出 DTO"),
            _item("backend_developer", source, "d-trouble", "scenario", "Retriever 返回空候选，但 /ask 仍返回了流畅答案。请说明最可能的边界错误与排查方法。", "应检查编排或 Generator 调用前是否少了空检索领域分支，再用故障注入断言空候选不会进入生成并且稳定映射为非成功语义。", "检查能否根据领域状态定位空检索后仍生成的编排缺口。", "troubleshooting", ["retrieval", "answer_generation"], "advanced", "能够用空检索故障注入排查错误回答"),
            _item("backend_developer", source, "d-evaluate", "scenario", "如何构建一组可回归的 Retriever 测试集，使其能单独判断候选相关性？", "为每个问题保留预期文档或文本段，覆盖命中、近义问法、边界和空结果，断言候选标识、排序与空检索状态，不用最终答案代替检索断言。", "检查是否能把 Retriever 效果从生成效果中分离并形成回归样本。", "effect_evaluation", ["retrieval", "effect_evaluation"], "intermediate", "能够构建带预期候选的检索回归测试集"),
            _item("backend_developer", source, "d-concept-chunk", "scenario", "比较两组 chunk_size 与 overlap 配置时，应如何解释其对关键契约完整性、候选噪声和上下文预算的影响？", "小块可降低噪声但可能拆散字段与约束，大块保留更多上下文但占用预算并引入无关内容；overlap 应用固定样本验证是否保留边界语义。", "检查是否能比较分块配置的可测试工程取舍。", "concept_understanding", ["text_chunking", "retrieval", "prompt_assembly"], "intermediate", "能够用回归样本比较两组分块配置", score=12),
            _item("backend_developer", source, "d-config-budget", "configuration", "为 /ask 配置 Top-K 和上下文预算时，应保留哪些可调参数、限制和可观测记录？", "集中配置 Top-K、候选最大字符或 token 预算与截断策略，并记录实际候选数、组装长度、检索和生成耗时；超限必须显式处理。", "检查是否把 Top-K 与 Prompt 上下文预算设计为可调、可观测配置。", "implementation_configuration", ["retrieval", "prompt_assembly", "service_deployment"], "advanced", "能够配置可调试的 Top-K 与上下文预算", score=12),
            _item("backend_developer", source, "d-trouble-timeout", "scenario", "/ask 的 P95 延迟突增，如何根据 request_id 日志判断超时集中在 embedding、Retriever 还是 Generator 层？", "按 request_id 比较各边界的开始、结束、耗时、输入计数和状态，找到首个耗时或输出异常的边界，然后隔离该适配器复现并检查取消边界。", "检查能否使用请求链日志定位超时所属层。", "troubleshooting", ["vector_embedding", "retrieval", "answer_generation", "service_deployment"], "advanced", "能够使用 request_id 日志隔离超时边界", score=12),
            _item("backend_developer", source, "d-evaluate-tradeoff", "scenario", "调整检索参数后，如何在同一回归中权衡召回、答案忠实性与端到端延迟？", "在固定问题集上分别记录预期候选是否命中、答案关键结论是否都被候选支持、各边界与端到端耗时，再使用明确阈值比较版本，不用单一综合分遮盖取舍。", "检查是否能将检索、生成和性能指标分开测量并做工程取舍。", "effect_evaluation", ["retrieval", "answer_generation", "effect_evaluation", "service_deployment"], "advanced", "能够用回归数据权衡召回、忠实性与延迟", score=12),
        ],
    )
    path = RagLearningPath(
        learner_segment="backend_developer",
        resource_source=source,
        current_node_id="d-contract",
        next_recommendation="先冻结接口与错误语义，再逐层实现和注入故障。",
        nodes=[
            _node("d-contract", "接口与领域边界", "冻结 /ask 契约和适配器协议。", ["rag_overview", "document_loading"], "接口契约与错误码表", "评审者可用契约编写客户端测试。", 60, "d-retrieval"),
            _node("d-retrieval", "检索管线实现", "实现可替换的切分、嵌入与检索边界。", ["text_chunking", "vector_embedding", "retrieval"], "检索适配器与单元测试", "命中、空结果和异常均有断言。", 150, "d-generation"),
            _node("d-generation", "生成接口与结构校验", "实现提示组装、输出校验和领域错误映射。", ["prompt_assembly", "answer_generation"], "可运行 /ask 路由", "无效输出不能以成功响应返回。", 150, "d-observe"),
            _node("d-observe", "日志与效果回归", "用日志、故障注入和问题集验证质量。", ["source_attribution_display", "effect_evaluation"], "失败测试和评估报告", "五类场景均能复现并定位。", 120, "d-deploy"),
            _node("d-deploy", "部署与交接", "完成健康检查、配置清单和回滚演练。", ["service_deployment"], "部署运行手册", "新环境可按手册启动、验证并回滚。", 90, None),
        ],
    )
    return RagResourcePackage(handout=handout, practice_guides=[practice], assessment=assessment, learning_path=path, sources=_sources(source))


def _backend_chapters() -> list[RagHandoutChapter]:
    topics = [
        ("d-architecture", "RAG 服务边界与请求生命周期", ["描述 /ask 从请求到响应的调用链", "为加载、检索和生成定义可替换接口"], ["rag_overview"], "FastAPI 路由不应同时承担文档解析、检索和 Provider 调用。把 loader、splitter、embedding、retriever、prompt builder 与 generator 定义为清晰边界，可以分别测试超时和错误语义。\n\n请求标识贯穿各层，日志只记录必要的计数、耗时和状态，不把敏感正文写入日志。", "一次 /ask 请求携带 request_id，依次记录检索候选数、提示长度和生成状态，路由只负责把领域结果映射为 HTTP 响应。", ["把所有步骤写进一个路由函数", "只记录最终 500 而没有边界状态"], "画出调用时序并为每个边界写出一个失败类型。"),
        ("d-loading", "Loader 契约与文档解析失败", ["定义加载输入输出及拒绝原因", "用固定样本验证解析稳定性"], ["document_loading"], "Loader 应返回受控文本和文档标识，并显式报告空文件、编码异常和不支持格式。FastAPI 上传成功不等于解析成功，业务层必须以解析结果为准。\n\n测试样本应包含正常、空正文和乱码边界；记录文档数与字符数用于调试，但不在本阶段构建 Markdown 检索。", "上传一份接口说明，loader 测试断言标题和关键字段可读；空文件返回领域错误而不是空字符串继续流转。", ["用文件扩展名代替内容校验", "吞掉解析异常后返回空列表"], "为正常、空正文和编码错误各写一个稳定断言。"),
        ("d-chunking", "分块参数、上下文预算与回归", ["说明分块大小与重叠的工程取舍", "建立不切断关键接口约束的回归样本"], ["text_chunking"], "分块配置影响召回与提示预算。块过小会拆开字段约束，块过大则挤占上下文并引入噪声。配置应集中管理，并通过固定文档样本回归段数和语义完整性。\n\n不要只断言块数量；还要检查关键标题、请求字段和错误说明是否仍在可理解范围内。", "把 /ask 请求字段与校验规则保留在同一文本段，并用测试防止调整 chunk_size 后二者被拆散。", ["把 chunk_size 当成越大越好", "只测段数不测语义边界"], "比较两组参数的候选质量与提示长度，记录取舍。"),
        ("d-embedding", "嵌入适配器与批处理边界", ["隔离嵌入 Provider 与业务接口", "处理批次、维度和失败重试"], ["vector_embedding"], "Embedding 适配器把文本批次转换为固定维度表示。业务代码依赖协议而非具体 Provider，便于测试批量失败、维度不符和超时。\n\n适配器应校验输入非空、返回数量和维度一致，并保留调用状态；本阶段不建设向量数据库或新的外部服务。", "为三段接口文档调用 embedding adapter，测试返回数量必须为三；若少一个向量，整批标记失败而不是错位写入。", ["默认 Provider 永远返回完整批次", "把模型名称散落在路由和服务中"], "写出批次少一项和维度不一致时的预期错误。"),
        ("d-retrieval", "Retriever 协议、Top-K 与过滤", ["定义检索结果的最小业务形状", "用命中和空结果测试 Top-K 取舍"], ["retrieval"], "Retriever 接收查询表示并返回有序候选。Top-K 不是固定真理，应结合相关性、延迟和提示预算选择，并把空结果作为正常领域状态处理。\n\n调试时比较查询、候选数量和排序变化，不把候选正文全量写日志。来源展示只能使用真实已有字段，不能由开发代码臆造。", "对 /ask 的“超时错误码”问题检索接口说明，比较 K=2 与 K=5 的候选噪声，并测试无匹配问题返回空候选。", ["用 200 加空答案掩盖空检索", "认为增加 Top-K 必然提升效果"], "固定五个问题，记录不同 Top-K 的候选相关性与延迟。"),
        ("d-prompt", "提示组装、输出 Schema 与错误映射", ["构建确定的提示输入结构", "区分 Provider 失败、结构失败和业务空结果"], ["prompt_assembly", "answer_generation"], "Prompt builder 只接收经过校验的问题和候选，输出顺序稳定，避免隐式拼接。Generator 返回值必须经过 Schema 校验，格式修复有次数边界，失败后进入显式回退或错误。\n\nFastAPI 路由不应因为能解析一段文本就宣布 REAL_LLM 成功；来源状态由真实执行路径汇总。", "Provider 为 /ask 返回缺少 answer 字段的 JSON 时，适配器记录 Schema 失败并返回领域错误，不构造一个看似成功的空答案。", ["用字符串查找代替输出 Schema", "把规则修补结果标为 real_llm"], "列出五种失败从适配器到 HTTP 的映射。"),
        ("d-evaluation", "来源展示与可回归效果评估", ["把候选质量和答案质量拆分断言", "为来源展示与失败语义建立测试"], ["source_attribution_display", "effect_evaluation"], "工程评估以固定问题集和可复现断言为核心。候选相关性、答案忠实性、来源展示以及空结果行为分别记录，避免一个综合百分比掩盖失败。\n\n来源展示测试只验证系统现有真实字段，不创建 citation 或 chunk 证据链。结果报告保留样本与结论，便于版本回归。", "在 /ask 回归中注入正确候选但错误生成，断言检索通过而答案忠实性失败，并检查界面来源字段未被伪造。", ["只用最终答案相似度代表全部质量", "没有样本明细却报告精确覆盖率"], "设计四个独立断言分别覆盖候选、答案、来源展示和空结果。"),
        ("d-deployment", "部署、健康检查与运行交接", ["设计健康检查和配置边界", "编写可执行回滚与故障定位手册"], ["service_deployment"], "部署不只是把 FastAPI 启动起来。需要区分进程存活、依赖可用和业务冒烟检查，环境变量清单只记录键和用途，不提交密钥。\n\n日志、超时、并发限制和回滚步骤必须在运行手册中可执行；变更检索或 Prompt 前先保留上一版本的回归结果。", "容器启动后先过 /health，再用固定 /ask 冒烟请求验证；生成依赖异常时健康状态与业务错误都能被运维识别。", ["健康检查只返回固定 200", "部署说明缺少回滚条件和验证步骤"], "让另一位开发者按手册从空环境启动并执行回滚演练。"),
    ]
    return [
        RagHandoutChapter(chapter_id=chapter_id, title=title, learning_objectives=objectives, knowledge_tags=tags, explanation=explanation, worked_example=example, common_misunderstandings=misunderstandings, checkpoint=checkpoint)
        for chapter_id, title, objectives, tags, explanation, example, misunderstandings, checkpoint in topics
    ]


def _build_operator_package(source: ResourceSource) -> RagResourcePackage:
    handout = RagHandout(
        learner_segment="knowledge_operator",
        resource_source=source,
        title="企业知识运营人员：可治理、可验收的 RAG 知识运营流程",
        summary="从文档准入、权限边界、检索抽检到问题闭环，建立责任明确的知识运营机制。",
        learning_objectives=[
            "建立带责任人、有效期和权限边界的文档准入清单",
            "用业务问题集验收检索、答案与来源展示",
            "形成问题分派、内容修订和持续运营复盘机制",
        ],
        chapters=_operator_chapters(),
    )
    practice = RagPracticeGuide(
        learner_segment="knowledge_operator",
        resource_source=source,
        title="企业报销制度 RAG 准入与验收演练",
        objective="为一组制度文档建立准入、权限、问题集、验收与运营闭环。",
        prerequisites=["准备已脱敏的现行制度和历史版本样本", "明确业务责任人与可访问人群"],
        steps=[
            RagPracticeStep(step_id="o-scope", title="界定业务范围", instruction="列出系统允许回答、必须转人工和禁止回答的问题边界。", expected_observation="形成带责任人的业务范围与升级清单。"),
            RagPracticeStep(step_id="o-admission", title="执行文档准入", instruction="核对标题、版本、有效期、责任人和重复文档，拒绝来源不明材料。", expected_observation="每份制度都有明确准入或拒绝结论。"),
            RagPracticeStep(step_id="o-permission", title="标记权限边界", instruction="按公开、内部和受限级别记录可见人群及审批要求。", expected_observation="受限内容不会进入无权用户的验收问题。"),
            RagPracticeStep(step_id="o-structure", title="抽检文本结构", instruction="检查标题层级、条件与结论是否在可理解文本段中。", expected_observation="发现并记录被拆散、混版或缺少上下文的段落。"),
            RagPracticeStep(step_id="o-questions", title="建立业务问题集", instruction="编写常见、边界、无答案和权限受限问题及预期处理。", expected_observation="问题集覆盖四类场景并有业务预期。"),
            RagPracticeStep(step_id="o-acceptance", title="执行来源与答案验收", instruction="逐题核对候选相关性、制度一致性、来源展示和权限行为。", expected_observation="形成逐题验收结论和问题责任归属。"),
            RagPracticeStep(step_id="o-operations", title="安排运营闭环", instruction="为失败项指定文档、配置或服务责任人、截止时间和复验条件。", expected_observation="问题单可以被跟踪、修订、复验和关闭。"),
        ],
        expected_deliverables=["文档准入与权限台账", "业务验收问题集", "逐题验收记录", "运营问题闭环清单"],
        validation_criteria=["每份准入文档有版本、有效期和责任人", "问题集包含无答案和权限受限场景", "每个失败项有归属、动作和复验条件"],
        common_errors=[
            RagCommonError(symptom="新旧制度同时被检索到", likely_cause="文档准入没有标记有效版本或下线旧版"),
            RagCommonError(symptom="无权限用户看到受限制度摘要", likely_cause="访问边界只写在说明中而未进入验收清单"),
        ],
        troubleshooting=[
            RagTroubleshootingItem(check="核对命中文档的版本、有效期和责任人", action="暂停问题发布并由责任人确认唯一现行版本", expected_result="复验只出现可用的现行制度内容"),
            RagTroubleshootingItem(check="使用不同权限角色执行同一受限问题", action="记录实际可见内容并提交权限配置责任人修正", expected_result="无权角色得到明确受限处理且不泄露正文"),
        ],
        knowledge_tags=[*COMMON_BEGINNER_TAGS, "knowledge_operations", "permission_boundaries"],
    )
    assessment = RagAssessment(
        learner_segment="knowledge_operator",
        resource_source=source,
        title="知识运营 RAG 四维验收评估",
        items=[
            _item("knowledge_operator", source, "o-concept", "scenario", "在 RAG 知识运营中，谁应对文档的来源、现行版本和业务有效性负责？运营人员如何验证？", "每份文档应有明确的业务责任人，责任人确认来源、版本、有效期和适用范围；运营人员通过准入台账和复验记录检查责任是否落实。", "检查是否能把文档正确性责任与系统检索责任分开。", "concept_understanding", ["document_loading", "knowledge_operations"], "intermediate", "能够界定文档责任人与运营复验责任"),
            _item("knowledge_operator", source, "o-config", "configuration", "为一份包含适用对象、限额和例外条款的制度文档选择业务分块规则，并说明抽检方法。", "应以可理解的制度小节为边界，保留标题、适用对象、限额、例外和审批条件；抽查文本段脱离前文后是否仍能独立理解。", "检查是否能将业务条件完整性转化为可执行的分块规则。", "implementation_configuration", ["text_chunking", "knowledge_operations"], "intermediate", "能够为制度文档配置可抽检的业务分块规则"),
            _item("knowledge_operator", source, "o-trouble", "scenario", "普通用户的候选中出现了敏感文档摘要，请给出停用、排查、分派和复验顺序。", "立即暂停相关问题并保留脱敏现象，核对文档权限级别、用户角色与检索过滤，将问题分派给权限配置责任人，修正后用有权和无权角色执行同题复验。", "检查是否能按权限事故边界控制影响并形成责任闭环。", "troubleshooting", ["retrieval", "permission_boundaries", "knowledge_operations"], "advanced", "能够组织敏感文档召回的权限排查与复验"),
            _item("knowledge_operator", source, "o-evaluate", "scenario", "怎样从真实业务中抽检 RAG 问题，并为每题保留可复核的验收结论？", "按高频、边界、无答案和权限受限场景分层抽样，逐题记录预期制度、候选版本、答案一致性、来源展示、权限行为和通过或整改结论。", "检查是否用有分层、有预期、有证据的业务样本执行抽检。", "effect_evaluation", ["retrieval", "source_attribution_display", "effect_evaluation"], "intermediate", "能够组织可复核的业务问题抽检"),
            _item("knowledge_operator", source, "o-concept-stale", "scenario", "为什么一份过期制度即使文字清晰，仍会污染 RAG 的候选和最终回答？", "过期制度可能与用户问法高度相似而被召回，Generator 又会忠实地组织错误版本的结论；因此版本、有效期与下线状态必须在准入和验收中显式检查。", "检查是否理解资料过期如何沿检索和生成链路扩散。", "concept_understanding", ["document_loading", "retrieval", "answer_generation"], "intermediate", "能够解释过期文档污染回答的责任链", score=12),
            _item("knowledge_operator", source, "o-config-questions", "configuration", "为一个制度知识库配置业务测试问题集，必须包含哪些场景、预期与责任字段？", "问题集至少覆盖高频、边界、无答案和权限受限场景，每题记录预期现行文档、适用条件、预期回答或升级行为、允许角色与失败责任人。", "检查是否能把业务范围与权限边界转化为可验收配置。", "implementation_configuration", ["prompt_assembly", "effect_evaluation", "permission_boundaries"], "intermediate", "能够配置含预期与责任人的业务问题集", score=12),
            _item("knowledge_operator", source, "o-trouble-source", "scenario", "业务答案看似正确，但来源展示为空。运营人员应如何核对、升级和设置复验条件？", "先将该题标记为不通过并保留脱敏现象，核对候选中是否有真实文档标识；若候选有标识则升级给展示或接口责任人，若候选也无依据则同时排查检索，复验必须能回到现行原文。", "检查是否不把流畅答案代替真实来源，并能准确升级责任。", "troubleshooting", ["retrieval", "source_attribution_display", "knowledge_operations"], "intermediate", "能够升级来源展示缺失并组织复验", score=12),
            _item("knowledge_operator", source, "o-evaluate-updates", "scenario", "如何为持续文档更新制定验收，避免新版上线后旧版仍污染回答？", "每次更新记录责任人、生效时间、旧版下线动作和受影响问题集；上线前后分别执行候选版本、答案口径、来源展示与权限行为复验，失败项含责任人、截止时间和关闭条件。", "检查是否建立可持续执行的版本更新验收闭环。", "effect_evaluation", ["document_loading", "source_attribution_display", "effect_evaluation", "knowledge_operations"], "intermediate", "能够制定带责任与复验条件的持续更新验收", score=12),
        ],
    )
    path = RagLearningPath(
        learner_segment="knowledge_operator",
        resource_source=source,
        current_node_id="o-boundary",
        next_recommendation="先明确范围、责任人与权限，再执行问题集验收。",
        nodes=[
            _node("o-boundary", "业务范围与权限边界", "定义可答、转人工、禁止回答及访问范围。", ["rag_overview", "permission_boundaries"], "范围与权限矩阵", "业务和安全责任人均确认边界。", 60, "o-admission"),
            _node("o-admission", "文档准入与版本治理", "建立文档版本、有效期、责任人和下线规则。", ["document_loading", "text_chunking"], "文档准入台账", "每份文档都有唯一现行状态。", 90, "o-acceptance"),
            _node("o-acceptance", "业务问题集验收", "抽检检索、答案和来源展示。", ["vector_embedding", "retrieval", "prompt_assembly", "answer_generation"], "逐题业务验收记录", "四类问题均有预期和实际结论。", 120, "o-remediation"),
            _node("o-remediation", "问题分派与复验", "按文档、配置和服务归属推动整改。", ["source_attribution_display", "effect_evaluation"], "整改与复验清单", "失败项有责任人、截止时间和关闭条件。", 60, "o-review"),
            _node("o-review", "运营复盘", "根据问题记录调整准入、抽检和更新节奏。", ["knowledge_operations"], "月度运营复盘纪要", "纪要列出事实、决策和下一周期行动。", 60, None),
        ],
    )
    return RagResourcePackage(handout=handout, practice_guides=[practice], assessment=assessment, learning_path=path, sources=_sources(source))


def _operator_chapters() -> list[RagHandoutChapter]:
    topics = [
        ("o-overview", "从业务问题到可信回答的责任链", ["区分知识运营中的资料治理、检索和回答责任", "定义可答与转人工范围"], ["rag_overview"], "知识运营把 RAG 看作一条责任链：业务提出问题范围，文档责任人维护现行资料，系统检索候选并生成回答，验收人员核对结果。每一步都应有负责人和升级路径。\n\n文档准入通过不等于每个回答正确，流畅回答也不能替代制度原文。", "报销制度问答由财务责任人确认范围，运营人员抽检，受限事项转人工处理。", ["认为上线后完全由技术团队负责", "把回答流畅度当成业务验收"], "为一个制度问题标出业务、文档、系统和验收责任人。"),
        ("o-admission", "文档准入、版本与有效期", ["建立准入必填项", "识别重复、过期和来源不明文档"], ["document_loading"], "文档加载前先做准入：确认来源、标题、版本、有效期、责任人和适用范围。来源不明或责任人缺失的材料不得作为正式制度进入学习资源。\n\n旧版下线和新版生效要有明确日期，避免检索同时看到冲突内容。", "季度报销制度更新时，新版经财务责任人批准后生效，旧版标记下线并保留审计记录。", ["文件更新日期等同于制度生效日期", "保留多个同名版本却不标状态"], "用准入清单审查三份样本文档并写出拒绝原因。"),
        ("o-structure", "文本结构与运营可读性", ["检查标题层级与条件完整性", "发现不利于检索的文档写法"], ["text_chunking"], "运营人员不实现切片算法，但要检查文档是否适合被拆成可理解段落。标题应表达主题，条件、例外和结论不应散落在无关章节。\n\n如果一个文本段脱离前文就无法判断适用对象，应回到源文档改写结构或向技术人员提出明确问题。", "把报销额度、适用职级和例外审批放在同一制度小节，避免检索只返回金额而缺少对象。", ["只追求段落短而忽略条件", "用内部简称做标题导致用户问题难以对应"], "抽查五个段落，标出脱离标题后仍能否独立理解。"),
        ("o-embedding", "理解语义匹配的运营风险", ["解释语义匹配为何能处理近义问法", "识别相似旧制度带来的风险"], ["vector_embedding"], "向量嵌入帮助系统把不同用词但意思相近的问题与文档对应。运营人员无需配置算法，但要准备真实业务问法和近义表达进行验收。\n\n语义相似也会让旧制度或相邻业务规则进入候选，因此版本治理和问题样本同样重要。", "员工问“差旅补助”，制度写“出差津贴”，语义匹配应找到现行规则，同时不应混入去年标准。", ["认为只有关键词完全相同才能命中", "认为语义相似可以忽略版本冲突"], "为同一制度条款收集三种真实问法并写出预期文档。"),
        ("o-retrieval", "候选内容抽检与知识缺口登记", ["判断候选是否相关且适用", "区分资料缺失与检索异常"], ["retrieval"], "检索抽检先看候选来自哪份现行制度、是否包含适用条件，再看回答。没有候选可能是资料未准入、用户问法不清或检索配置问题，应按责任归属登记。\n\n本阶段不建设 knowledge_insufficient 字段，只在运营流程中诚实记录无材料现象和后续动作。", "抽检“外地培训交通费”时，候选命中普通差旅但缺少培训条件，运营人员标记为不完整并指派制度责任人确认。", ["候选出现关键词就判定通过", "把所有空结果都归为技术故障"], "对命中、错版和空结果各写一条责任归属。"),
        ("o-answer", "提示规则、回答口径与人工升级", ["定义回答应遵循的业务口径", "识别超出候选材料的结论"], ["prompt_assembly", "answer_generation"], "提示词组装会把问题、候选内容和回答规则交给模型。运营侧应明确不得扩展制度结论、条件不全时应克制、敏感问题应转人工等口径。\n\n答案生成只能组织候选内容，不能代替制度审批。抽检时逐句回到候选和原文核对。", "制度只规定一般报销上限，回答却承诺特殊审批一定通过，运营人员应判为超出口径并转财务确认。", ["把模型建议当成正式审批", "只检查答案结论而忽略适用条件"], "圈出样例答案中每个承诺性词语并回到制度核对。"),
        ("o-evaluation", "来源展示与业务验收量表", ["设计逐题可复核的验收记录", "避免无样本依据的精准百分比"], ["source_attribution_display", "effect_evaluation"], "来源展示帮助用户回到真实文档核对，但展示名称必须来自系统已有数据，不能编造。业务验收按问题样本记录候选相关性、制度一致性、条件完整性和权限表现。\n\n结论使用通过、需整改、阻断等离散状态，并保留样本事实；没有样本就标未测量。", "月度抽检二十个报销问题，逐题附制度版本和人工结论；未覆盖的海外差旅场景标为未测量而不是估算通过率。", ["展示文档名就等于回答有依据", "没有测试明细却公布精确覆盖率"], "为四类问题各设计一个验收项和失败处置。"),
        ("o-operations", "权限边界、更新节奏与运营复盘", ["建立权限验收和问题闭环", "用责任人与复验条件推动持续改进"], ["knowledge_operations", "permission_boundaries"], "知识运营需要把权限边界纳入文档准入和验收：谁能看到哪类制度、越权时如何处理、责任人是谁。受限正文不能因为摘要或日志而泄露。\n\n问题单按文档、配置或服务归属分派，包含截止时间和复验条件；月度复盘根据真实失败样本调整准入与抽检节奏。", "薪酬制度仅对特定角色开放，运营人员用有权和无权账号验收，同步记录权限责任人和异常关闭条件。", ["只在培训材料里说明权限而不实际验收", "问题单关闭时没有复验样本"], "完成一次权限双角色验收并写出问题关闭标准。"),
    ]
    return [
        RagHandoutChapter(chapter_id=chapter_id, title=title, learning_objectives=objectives, knowledge_tags=tags, explanation=explanation, worked_example=example, common_misunderstandings=misunderstandings, checkpoint=checkpoint)
        for chapter_id, title, objectives, tags, explanation, example, misunderstandings, checkpoint in topics
    ]


def _item(
    segment: LearnerSegment,
    source: ResourceSource,
    item_id: str,
    question_type: QuestionType,
    prompt: str,
    answer: str,
    explanation: str,
    dimension: AssessmentDimension,
    tags: list[KnowledgeTag],
    difficulty: Difficulty,
    capability: str,
    *,
    score: int = 13,
) -> RagAssessmentItem:
    return RagAssessmentItem(
        learner_segment=segment,
        resource_source=source,
        item_id=item_id,
        question_type=question_type,
        prompt=prompt,
        reference_answer=answer,
        explanation=explanation,
        assessment_dimension=dimension,
        knowledge_tags=tags,
        difficulty=difficulty,
        expected_capability=capability,
        score=score,
    )


def _node(
    node_id: str,
    title: str,
    goal: str,
    tags: list[KnowledgeTag],
    deliverable: str,
    criteria: str,
    minutes: int,
    next_node_id: str | None,
) -> RagLearningPathNode:
    return RagLearningPathNode(
        node_id=node_id,
        title=title,
        goal=goal,
        knowledge_tags=tags,
        required_deliverable=deliverable,
        completion_criteria=criteria,
        recommended_minutes=minutes,
        next_node_id=next_node_id,
    )
