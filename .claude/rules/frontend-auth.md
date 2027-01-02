---
paths:
  - "frontend/app/_components/auth/**/*"
  - "frontend/app/_components/AuthGuard*.tsx"
  - "frontend/app/_components/LoginPage.tsx"
  - "frontend/app/_components/ForcePasswordChange.tsx"
  - "frontend/app/_components/NavigationBar.tsx"
  - "frontend/app/_components/MobileNavMenu*.tsx"
  - "frontend/app/lib/extensionConnection*.ts"
  - "frontend/app/lib/mcpConnection*.ts"
  - "frontend/app/lib/uploadConnection*.ts"
---

# Sign-in, password and access-token UI

- `AuthGuard.tsx` gates on `must_change_password` → `ForcePasswordChange.tsx`, mirroring the server-side gate. `LoginPage` swaps its card body between sign-in and the two recovery panels in `auth/`
- `auth/ChangePasswordDialog.tsx` is opened from the `KeyIcon` in `NavigationBar`, **not** Settings — that tab is `adminOnly` and every `/settings` endpoint requires `get_admin_user_id`, so a non-admin would never reach it. Shares `auth/changePassword.ts` with `ForcePasswordChange`
- `auth/AccessTokensDialog.tsx` (personal access tokens: MCP, browser extension and upload scripts) lives in the account menu for the same reason, for every user, whether or not MCP is on. `/auth/me`'s `mcp_enabled` gates only the dialog's **AI agent (MCP)** choice, because the server 404s MCP-token creation while MCP is off; without it the dialog offers extension and upload tokens. The created view branches on the new token's `scope`: MCP gets the `claude mcp add` / `mcp.json` snippets, an extension token gets its server URL (`lib/extensionConnection.ts`), an upload token gets `curl` and `scripts/upload_media.py` commands (`lib/uploadConnection.ts`). The plaintext token is cleared on close so reopening can never show it again
