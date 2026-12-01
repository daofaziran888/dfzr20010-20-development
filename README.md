# 体育赛事编排调度服务

赛程主管、裁判组和代表队通过调度服务管理比赛项目、场次编排、成绩录入和排名计算，确保每个赛项的赛程不冲突、成绩可溯源。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

## 仲裁名册

仲裁员按争议队员条件筛选当场有效名册、出具参赛证明单；仲裁秘书在已受理申诉下补收参赛人证词。

- `GET /api/arbitration/participants?场次=…&历史队伍=…&参赛号码=…`：三项组合查询，仅返回该场当日有效名册（另一年份/另一赛项的同名队员不作为候选）。翻页时回传响应中的 `snapshot`，同一组结果在名册更新后不重复、不丢项；证明校验失败需要重选时，用原争议条件（不带 `snapshot`）重新查询即可获得新快照。
- `POST /api/arbitration/certificates`：为当场有效名册中的号码出具参赛证明单，确认实际符合资格的号码与代表队；名册更正后同场同号旧证明单自动失效。
- `POST /api/arbitration/protests/{申诉id}/testimonies`：在已受理申诉下补收证词，以参赛证明单核定能否入卷。更正前已收到的证词，队伍未变更则沿原采集凭据入卷；队伍已更正则置为待确认、按正确队伍补签。校验失败返回 HTTP 422 并在 `detail.reselect` 回带原争议条件。
- `GET /api/arbitration/protests/{申诉id}/certificate`：已受理申诉凭有效参赛证明单还原所用号码与代表队。

名册更正（`roster_correction`）、参赛证明单（`participation_certificate`）与参赛人证词（`testimony`）同时支持通用资源接口 `GET/POST /api/{模块}` 与 `POST /api/{模块}/{id}/actions`。
