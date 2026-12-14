# 用户 OpenAPI 部署与核验

规范由 `src/aiops_diagnostics/gateway/public_openapi.py` 从允许公开的路由和请求模型生成。
`GET /v1/openapi.json` 是 OpenAPI 3.1 JSON，`GET /v1/docs` 是不加载外部脚本的中文查阅页。
导入测试工具后按规范选择个人身份。媒体签名URL不附个人令牌；管理和回调不在公开清单中。

## 交付

代码通过同一PR的确定性CI后合并；发布负责人显式选择版本SHA发起CD后，才调用 `deploy/deploy-41.sh` 交付Gateway。
本轮已只读确认API域名的现有`/v1/`代理可承接，无需新增Nginx配置或开放端口。
不把H5同源代理的路径白名单扩大成整个API面；测试工具使用API基址。
部署失败沿用CD和[41手册](env-41-runbook.md)的恢复流程，不直接修改运行代码。

## 可重复核验

本地运行 `uv run pytest tests/gateway/test_public_openapi.py`，并按
`verify-aiops-gateway` 技能启动一次性数据根的真实Gateway。
通过回环HTTP读取下列两个新地址，另验无凭据业务请求仍401；结束后关闭该临时进程。

部署后在本地检出与部署版本相同的仓库提交，再发下列 GET；不提交问题、不读业务数据、不调用模型：

```bash
(
set -eu
curl --fail --max-time 20 https://api.mall.qushiyun.com/v1/openapi.json -o /tmp/aiops-public-openapi.json
python - /tmp/aiops-public-openapi.json docs/testing-api-guide.md <<'PY'
import json
import re
import sys
from pathlib import Path

spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
if spec.get("openapi") != "3.1.0":
    raise SystemExit("预期 OpenAPI 3.1.0")
guide = Path(sys.argv[2]).read_text(encoding="utf-8")
verbs = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
documented = {
    (method.lower(), path.split("?", 1)[0])
    for method, path in re.findall(
        r"\| [A-Z]\d{2} \| `(GET|PUT|POST|DELETE|OPTIONS|HEAD|PATCH|TRACE) ([^`]+)`", guide
    )
}
if not documented:
    raise SystemExit("未从测试指南读取到接口清单")
actual = {
    (method, path)
    for path, item in spec["paths"].items()
    for method in item
    if method in verbs
}
if actual != documented:
    raise SystemExit(f"额外操作：{sorted(actual - documented)}；缺少操作：{sorted(documented - actual)}")
print(f"已核对 {len(actual)} 个操作")
PY
curl --fail --max-time 20 https://api.mall.qushiyun.com/v1/docs -o /tmp/aiops-public-api-docs.html
status=$(curl --silent --show-error --max-time 20 -o /dev/null -w '%{http_code}' https://api.mall.qushiyun.com/v1/faq/catalog)
if [ "$status" != 401 ]; then
    printf '预期 HTTP 401，实际 HTTP %s\n' "$status" >&2
    exit 1
fi
printf 'HTTP %s\n' "$status"
)
```

预期：规范的 HTTP 方法和路径与同版本[测试指南](../testing-api-guide.md)清单完全一致，不多也不少；HTML 链接指向同源规范且无外部脚本；最后请求 401。
规范有效性用独立 `openapi-spec-validator` 校验；无需将它加入运行时依赖。
保留构建/合并修订、时间、HTTP状态与规范摘要。JSON有效不等于全部业务能力已验收。
