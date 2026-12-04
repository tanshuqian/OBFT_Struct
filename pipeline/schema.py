from pydantic import BaseModel, Field, field_validator
from typing import Optional, List, Dict


class StatusDetail(BaseModel):
    status: int = Field(default=-1, description="-1:未提及, 0:否认, 1:承认")
    details: Optional[str] = None


class OBHChild(BaseModel):
    childGender: Optional[int] = None
    childLiving: int = Field(default=-1, description="-1:未提及, 0:否, 1:是")
    childDeath: int = Field(default=-1, description="-1:未提及, 0:否, 1:是")
    childDeathTime: Optional[str] = None
    childDeathNote: Optional[str] = None
    neonateWeight: Optional[str] = None
    sequelaNote: Optional[str] = None

    @field_validator('childLiving', 'childDeath', mode='before')
    def normalize_tristate(cls, v):
        # Java 端只接受 int 三状态，兼容历史 bool/None 入参
        if v is None:
            return -1
        if isinstance(v, bool):
            return 1 if v else 0
        return v


class OBHEntry(BaseModel):
    gravidityindex: Optional[int] = None
    year: Optional[str] = None
    month: Optional[str] = None
    vaginalDelivery: Optional[int] = None
    cesareanSection: Optional[int] = None
    naturalAbortion: Optional[int] = None
    medicalAbortion: Optional[int] = None
    surgicalAbortion: Optional[int] = None
    currettageAbortion: Optional[int] = None
    currettage: Optional[int] = None
    biochemicalAbortion: Optional[int] = None
    inducedLabor: Optional[int] = None
    fetusdeath: Optional[int] = None
    preterm: Optional[int] = None
    term: Optional[int] = None
    forceps: Optional[int] = None
    vacuumAssisted: Optional[int] = None
    breechMidwifery: Optional[int] = None
    hemorrhage: Optional[int] = None
    puerperalFever: Optional[int] = None
    fetalcount: Optional[int] = None
    hospital: Optional[str] = None
    exceptionalcase: Optional[str] = None
    children: List[OBHChild] = Field(default_factory=list)


class HPI(BaseModel):
    lmp: Optional[str] = None
    edd: Optional[str] = None
    sureEdd: Optional[str] = None
    conceiveMode: Optional[str] = None
    conceiveModeNote: Optional[str] = None
    chiefcomplaint: Optional[str] = None
    otherNote: Optional[str] = None
    # 现病史备注：消费端 Java @JsonProperty("hpiNote")，血红蛋白/铁蛋白等血液指标落此字段
    hpiNote: Optional[str] = None


class PMH(BaseModel):
    hypertension: StatusDetail = Field(default_factory=StatusDetail)
    hypertensionNote: Optional[str] = None
    diabetes: StatusDetail = Field(default_factory=StatusDetail)
    diabetesNote: Optional[str] = None
    cardiacDisease: StatusDetail = Field(default_factory=StatusDetail)
    cardiacDiseaseNote: Optional[str] = None
    thyroidDisease: StatusDetail = Field(default_factory=StatusDetail)
    thyroidDiseaseNote: Optional[str] = None
    operationHistory: StatusDetail = Field(default_factory=StatusDetail)
    operationHistoryNote: Optional[str] = None
    allergyDrug: StatusDetail = Field(default_factory=StatusDetail)
    allergyDrugNote: Optional[str] = None
    allergyFood: StatusDetail = Field(default_factory=StatusDetail)
    allergyFoodNote: Optional[str] = None
    allergyOther: StatusDetail = Field(default_factory=StatusDetail)
    allergyOtherNote: Optional[str] = None
    transfusionHistory: StatusDetail = Field(default_factory=StatusDetail)
    transfusionHistoryNote: Optional[str] = None
    infectiousHistory: StatusDetail = Field(default_factory=StatusDetail)
    infectiousHistoryNote: Optional[str] = None
    otherNote: Optional[str] = None

# 【补充缺失的类】：月经及婚育史
class AdditionalHistory(BaseModel):
    menarche: Optional[int] = None
    menstrualCycle: Optional[str] = None
    otherNote: Optional[str] = None
    menstrualPeriod: Optional[str] = None
    menstrualVolume: Optional[str] = None
    dysmenorrhea: StatusDetail = Field(default_factory=StatusDetail)
    dysmenorrheaNote: Optional[str] = None
    maritalStatus: Optional[str] = None
    maritalYears: Optional[int] = None
    nearRelation: StatusDetail = Field(default_factory=StatusDetail)
    nearRelationNote: Optional[str] = None


class PersonalHistory(BaseModel):
    smoke: StatusDetail = Field(default_factory=StatusDetail)
    smokeNote: Optional[str] = None
    alcohol: StatusDetail = Field(default_factory=StatusDetail)
    alcoholNote: Optional[str] = None
    hazardoussubstances: StatusDetail = Field(default_factory=StatusDetail)
    hazardoussubstancesNote: Optional[str] = None
    radioactivity: StatusDetail = Field(default_factory=StatusDetail)
    radioactivityNote: Optional[str] = None
    medicine: StatusDetail = Field(default_factory=StatusDetail)
    medicineNote: Optional[str] = None
    otherNote: Optional[str] = None


class FamilyHistory(BaseModel):
    diabetes: StatusDetail = Field(default_factory=StatusDetail)
    diabetesNote: Optional[str] = None
    hypertension: StatusDetail = Field(default_factory=StatusDetail)
    hypertensionNote: Optional[str] = None
    birthdefects: StatusDetail = Field(default_factory=StatusDetail)
    birthdefectsNote: Optional[str] = None
    heritableDisease: StatusDetail = Field(default_factory=StatusDetail)
    heritableDiseaseNote: Optional[str] = None
    otherNote: Optional[str] = None


class PhysicalExam(BaseModel):
    systolic: Optional[int] = None
    diastolic: Optional[int] = None
    preheight: Optional[float] = None
    preweight: Optional[float] = None
    otherNote: Optional[str] = None
    systolic2: Optional[int] = None
    diastolic2: Optional[int] = None
    systolic3: Optional[int] = None
    diastolic3: Optional[int] = None
    pulse: Optional[int] = None
    heartrate: Optional[int] = None
    weight: Optional[float] = None
    bmi: Optional[float] = None
    skin: StatusDetail = Field(default_factory=StatusDetail)
    skinNote: Optional[str] = None
    thyroid: StatusDetail = Field(default_factory=StatusDetail)
    thyroidNote: Optional[str] = None
    breast: StatusDetail = Field(default_factory=StatusDetail)
    breastNote: Optional[str] = None
    respiratory: StatusDetail = Field(default_factory=StatusDetail)
    respiratoryNote: Optional[str] = None
    rales: StatusDetail = Field(default_factory=StatusDetail)
    ralesNote: Optional[str] = None
    heartrhythm: StatusDetail = Field(default_factory=StatusDetail)
    heartrhythmNote: Optional[str] = None
    murmurs: StatusDetail = Field(default_factory=StatusDetail)
    murmursNote: Optional[str] = None
    liver: StatusDetail = Field(default_factory=StatusDetail)
    liverNote: Optional[str] = None
    spleen: StatusDetail = Field(default_factory=StatusDetail)
    spleenNote: Optional[str] = None
    spine: StatusDetail = Field(default_factory=StatusDetail)
    spineNote: Optional[str] = None
    physiologicalreflection: StatusDetail = Field(default_factory=StatusDetail)
    physiologicalreflectionNote: Optional[str] = None
    pathologicalreflection: StatusDetail = Field(default_factory=StatusDetail)
    pathologicalreflectionNote: Optional[str] = None
    edema: StatusDetail = Field(default_factory=StatusDetail)
    edemaNote: Optional[str] = None

    @field_validator('preweight')
    def validate_weight(cls, v):
        if v is not None and (v < 30.0 or v > 150.0): return None
        return v


# 【补充缺失的类】：产科/妇科专科检查
class GynecologicalExam(BaseModel):
    fundalHeight: Optional[float] = None
    engagement: Optional[str] = None
    otherNote: Optional[str] = None
    waistHip: Optional[float] = None
    vulva: Optional[str] = None
    vagina: Optional[str] = None
    cervix: Optional[str] = None
    uterus: Optional[str] = None
    adnexa: Optional[str] = None
    fetusExam: List["FetusExam"] = Field(default_factory=list)


class FetusExam(BaseModel):
    index: int = Field(..., description="胎儿序号")
    fetalHeartRate: Optional[int] = None
    fetalPosition: Optional[str] = None
    position: Optional[str] = None
    presentation: Optional[str] = None


class Advice(BaseModel):
    prescription: Optional[str] = Field(default=None, description="药品处方描述")
    exam: Optional[str] = Field(default=None, description="检验检查描述")
    appointmentCycle: Optional[int] = None
    appointmentType: Optional[str] = None
    appointmentDate: Optional[str] = None
    appointmentPeriod: Optional[str] = None
    visitDate: Optional[str] = None
    doctorName: Optional[str] = None


class MedicalRecord(BaseModel):
    # 1. 基本属性与就诊元数据 (顶层)
    dov: Optional[str] = None
    gwov: Optional[str] = None
    age: Optional[int] = None
    eddAge: Optional[int] = None
    bmi: Optional[float] = None
    gravidity: Optional[int] = None
    parity: Optional[int] = None

    # 子模块
    obh: List[OBHEntry] = Field(default_factory=list)
    hpi: HPI = Field(default_factory=HPI)
    pmh: PMH = Field(default_factory=PMH)
    additional_medical_history: AdditionalHistory = Field(default_factory=AdditionalHistory)
    personal_history: PersonalHistory = Field(default_factory=PersonalHistory)
    fh: FamilyHistory = Field(default_factory=FamilyHistory)
    physicalExamination: PhysicalExam = Field(default_factory=PhysicalExam)
    gynecologicalExamination: GynecologicalExam = Field(default_factory=GynecologicalExam)
    fetusExam: Dict[int, FetusExam] = Field(default_factory=dict)
    advice: Advice = Field(default_factory=Advice)

    def apply_patch(self, patch: dict) -> None:
        _apply_patch(self, patch)

    def get_summary(self):
        data = self.model_dump()
        fetus_list = list(data['fetusExam'].values())
        data['gynecologicalExamination']['fetusExam'] = fetus_list
        data.pop('fetusExam', None)
        return data


# 移植自旧引擎 stage2_4_after_llm.PostStructureStage24._apply_patch
def _apply_patch(state: MedicalRecord, patch: dict) -> None:
    def _append_text(existing: str, incoming: str) -> str:
        if not incoming:
            return existing
        if not existing:
            return incoming
        if incoming in existing:
            return existing
        return f"{existing}；{incoming}"

    def _merge_status_detail(existing: StatusDetail, incoming: StatusDetail) -> StatusDetail:
        if existing is None:
            return incoming
        if incoming is None:
            return existing
        if existing.status == 1 and incoming.status in (0, -1):
            return existing
        if existing.status == 0 and incoming.status == 1:
            return incoming
        if existing.status == -1:
            return incoming
        if incoming.status == existing.status and incoming.details:
            merged_details = _append_text(existing.details, incoming.details)
            return StatusDetail(status=existing.status, details=merged_details)
        return incoming

    gravidity_val = patch.get("root", {}).get("gravidity", state.gravidity)
    obh_patch = patch.get("obh")
    if isinstance(obh_patch, dict) and "entries" in obh_patch:
        # 兼容旧 patch 形态（{"entries": [...]}）
        obh_entries = obh_patch.get("entries") or []
    elif isinstance(obh_patch, list):
        obh_entries = obh_patch
    else:
        obh_entries = []

    # 真实孕产史条目（带 gravidityindex）与标量条目（仅本次胎数/新生儿情况）区分：
    # 首次妊娠（gravidity<2 或未提取）时标量条目不落表，维持旧 gravidity 门槛跳过 obh domain 的语义
    real_entries = [e for e in obh_entries
                    if isinstance(e, dict) and e.get("gravidityindex") is not None]

    if gravidity_val is None or gravidity_val < 2:
        state.obh = [OBHEntry(**entry) for entry in real_entries]
    elif obh_entries:
        state.obh = [OBHEntry(**entry) for entry in obh_entries]

    for domain in [
        "obh", "hpi", "pmh", "additional_medical_history", "personal_history",
        "fh", "physicalExamination", "gynecologicalExamination", "advice"
    ]:
        if domain == "obh":
            continue  # obh 已在上方按完整列表整体落表
        if domain in patch and patch[domain]:
            domain_model = getattr(state, domain)
            for field, value in patch[domain].items():
                if value is not None and value != []:
                    try:
                        current_value = getattr(domain_model, field)
                        if isinstance(current_value, StatusDetail) and isinstance(value, StatusDetail):
                            merged = _merge_status_detail(current_value, value)
                            setattr(domain_model, field, merged)
                            continue

                        if isinstance(current_value, str) and isinstance(value, str) and field.endswith("Note"):
                            merged = _append_text(current_value, value)
                            setattr(domain_model, field, merged)
                            continue

                        # chiefcomplaint：去噪、去重、累积
                        if field == "chiefcomplaint" and isinstance(value, str):
                            _noise = {"存在", "无", "有", "是", "否认", "疼痛", "不适", "症状", "未提及"}
                            if value.strip() in _noise:
                                continue  # 过滤 LLM 误标的值占位符
                            if isinstance(current_value, str) and current_value:
                                if value in current_value:
                                    continue  # 去重
                                merged = _append_text(current_value, value)
                                setattr(domain_model, field, merged)
                            else:
                                setattr(domain_model, field, value)
                            continue

                        if isinstance(current_value, list):
                            if domain == "obh" and field == "children":
                                for item in value:
                                    if isinstance(item, OBHChild):
                                        current_value.append(item)
                                    elif isinstance(item, dict):
                                        current_value.append(OBHChild(**item))
                            else:
                                current_value.extend(value)
                        else:
                            setattr(domain_model, field, value)
                    except Exception as e:
                        msg = e.errors()[0]['msg'] if hasattr(e, 'errors') else str(e)
                        print(f"[blocked] {domain}.{field}: {msg}")

    # OBH 校验：由既往孕产史推导孕次/产次，包含死胎，0 也覆盖
    def _sum_obh_field(entries: list, field: str) -> int:
        total = 0
        for entry in entries:
            val = getattr(entry, field, None)
            if isinstance(val, (int, float)):
                total += int(val)
        return total

    def _sum_abortion(entries: list) -> int:
        abortion_fields = [
            "naturalAbortion", "medicalAbortion", "surgicalAbortion",
            "currettageAbortion", "currettage", "biochemicalAbortion",
            "inducedLabor", "fetusdeath"
        ]
        return sum(_sum_obh_field(entries, field) for field in abortion_fields)

    def _is_delivery_entry(entry) -> bool:
        # 条目级判定分娩：任一分娩方式或孕龄（早产/足月）>0 即计 1 次产次。
        # 避免"足月顺产"（term+vaginalDelivery 同条）按字段求和被双算
        delivery_markers = [
            "vaginalDelivery", "cesareanSection", "forceps",
            "vacuumAssisted", "breechMidwifery", "preterm", "term"
        ]
        return any(
            isinstance(getattr(entry, field, None), (int, float)) and getattr(entry, field, None) > 0
            for field in delivery_markers
        )

    # 仅真实孕产史条目（带 gravidityindex）参与孕次/产次推导，
    # 排除仅含本次胎数等标量的条目，避免 len+1 重复计数
    obh_entries = [
        e for e in (state.obh if isinstance(state.obh, list) else [])
        if getattr(e, "gravidityindex", None) is not None
    ]
    a_count = _sum_abortion(obh_entries)
    delivery_count = sum(1 for entry in obh_entries if _is_delivery_entry(entry))

    if obh_entries:
        # 有 OBH 条目时：每个条目代表一次既往妊娠，+1 为当前妊娠
        calc_parity = delivery_count
        calc_gravidity = len(obh_entries) + 1
        # 交叉校验：delivery_count + a_count 应等于 len(obh_entries)
        event_sum = delivery_count + a_count
        if event_sum != len(obh_entries):
            print(f"[OBH校验] ⚠ 事件求和({event_sum}) ≠ 条目数({len(obh_entries)})，"
                  f"可能存在未归类的妊娠条目（delivery={delivery_count}, abortion={a_count}）")
    else:
        # 无 OBH 条目时：保留 LLM 提取的原始值，仅推导 parity=0
        calc_parity = 0
        calc_gravidity = state.gravidity if state.gravidity is not None else 1
        if state.parity is not None:
            calc_gravidity = max(calc_gravidity, state.parity + 1)
        print(f"[OBH校验] 无既往孕产史条目，保留原始孕次={calc_gravidity}")

    if state.gravidity != calc_gravidity:
        print(f"[OBH校验] gravidity {state.gravidity} -> {calc_gravidity}")
    state.gravidity = calc_gravidity

    if state.parity != calc_parity:
        print(f"[OBH校验] parity {state.parity} -> {calc_parity}")
    state.parity = calc_parity

    if "root" in patch and patch["root"]:
        for field, value in patch["root"].items():
            if field in ("gravidity", "parity"):
                continue
            setattr(state, field, value)

    if "fetusExam" in patch:
        for index, fetus_data in patch["fetusExam"].items():
            if index in state.fetusExam:
                for k, v in fetus_data.items():
                    setattr(state.fetusExam[index], k, v)
            else:
                state.fetusExam[index] = FetusExam(**fetus_data)
