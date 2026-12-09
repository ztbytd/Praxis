"""Model-facing instructions for submitting governed approval requests."""

APPROVAL_SUBMISSION_GUIDANCE = (
    "调用本工具是提交审批申请，不是批准或直接执行。"
    "用户授权发起该任务时，先提交工具请求以创建审批单；"
    "不需要先取得尚未创建的审批单的批准。"
    "独立审核者通过执行环境处理审批，模型不得代批。"
    "PENDING_APPROVAL 表示待审而非成功；"
    "仅依据工具返回的审批与执行事实报告结果。"
)
