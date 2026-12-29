# 更新日志

## v0.2.1（2026-12-29）

- 每日奖励状态新增 `wechat_required` 判定：为 `true` 时不提交 claim，直接返回 `ineligible`（提示先在 QuWork 客户端绑定微信），避免无意义的领取请求。
- 汇总行补充 `ineligible` 计数。
- 新增离线测试（仅 GET 状态、不 POST、不写 `confirming` 台账）。

## v0.2.0（2026-12-18）

- 任务中心（best-effort）：签到后读取 `GET /api/user/invite/summary` 邀请概览与 `GET /api/user/benefit/monthly-gifts` 月月送列表。
- 新增 `QUWORK_REDEEM_ORDER_ID`（权益兑换，`POST /api/user/benefit/redeem`，int64 订单号）与 `QUWORK_INVITE_CODE`（`POST /api/user/activate` 绑定邀请码）环境变量。
- 任务中心失败只附注，不影响每日奖励结论；新增离线测试。
- 客户端版本头升至 `1.7.5`（平台已要求 ≥ 1.6.5，旧 1.6.0 会回 client_version_too_low）。

## v0.1.0（2026-11-12）

- 内部 POC：每日奖励先查状态，再领取，最后回读 `claimed=true`。
- 首次提交前保存 `confirming` 台账；结果不明时下一轮只回查，不重复 POST。
- accessToken 失效时自动调用一次续期并原子回写本地状态。
- 多账号、单账号、代理、只查询模式和企业微信/PushPlus 推送。
- 附带本机 QuWork 凭据只读提取工具，默认脱敏，`--export` 才输出完整 JSON。
- 当前协议来源为 `implemented_unverified`，尚不能用单元测试替代真实账号到账验证。
