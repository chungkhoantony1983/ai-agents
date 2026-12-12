# ai-agents

Thư viện vai trò (agent) và skill dùng chung cho mọi dự án Claude Code, kèm **Văn phòng AI**: trang web xem trực tiếp agent nào đang làm gì và ai đang giao việc cho ai.

## Có gì

| Thư mục | Nội dung |
|---------|----------|
| `agents/` | `ba`, `dev`, `reviewer`, `tester`, `techlead`, `marketing`, viết chung, đọc bối cảnh từ `CLAUDE.md` của dự án |
| `skills/team/` | `/team <yêu cầu>`: người điều phối tự chọn cấp S/M/L và giao việc cho đúng vai trò |
| `office/` | Server nhỏ (chỉ Python có sẵn) + `app.html`: một trang dùng chung cho văn phòng trên Mac (trực tiếp) và artifact trên điện thoại |
| `install.py` | Tạo symlink và đăng ký hook |

## Cài đặt (một lần)

```bash
git clone https://github.com/chungkhoantony1983/ai-agents.git ~/Documents/project/ai-agents
python3 ~/Documents/project/ai-agents/install.py
```

- Agent và skill được link vào `~/.claude/agents` và `~/.claude/skills`, nên **mọi dự án** đều dùng được, không cần chép file. Cập nhật bằng `git pull` là mọi dự án nhận bản mới.
- Dự án có agent cùng tên trong `.claude/agents/` thì bản của dự án được ưu tiên (Claude Code tự làm vậy). Ví dụ `tiktok_affiliate` vẫn dùng agent riêng của nó.
- Chỉ muốn gắn vào một dự án: `python3 install.py --project <thư mục dự án>`.
- Gỡ: `python3 install.py --uninstall`. File `~/.claude/settings.json` được sao lưu thành `settings.json.bak-<giờ>` mỗi lần chạy.

### Thêm vai trò mới

Tạo `agents/<tên>.md` (frontmatter `name`, `description`, `tools`, `model`), chạy lại `install.py`, rồi thêm một dòng vào bảng phân vai trong `skills/team/SKILL.md`. Nếu muốn có màu và nhãn riêng trên Văn phòng AI, thêm vào `ROLES` trong `office/index.html`.

### Bối cảnh riêng của từng dự án

Agent dùng chung không chứa gì riêng của dự án. Hãy ghi vào `CLAUDE.md` của dự án: sản phẩm là gì, ai dùng, lệnh chạy/test, ràng buộc (dữ liệu nhạy cảm, quota, ngành hàng).

## Văn phòng AI

Bấm đúp `office/mo-van-phong.command`, hoặc:

```bash
python3 ~/Documents/project/ai-agents/office/server.py
```

rồi mở http://127.0.0.1:4317.

- Ba phòng, mỗi vai trò đúng **một người** (không nhân bản theo phiên): **giám đốc** (bạn, Claude PM), **kinh doanh & phân tích** (BA Lan, Marketing Vy), **phát triển** (Dev Minh, Reviewer Hùng, Tester Thảo, Tech Lead Quân). Mọi phiên và subagent cùng vai trò gộp vào một người: **Đang làm** nếu có ít nhất một đang chạy (hiện số việc song song và các dự án), còn lại là **Rảnh**; đang làm mà im lặng quá 30 phút thì coi là rảnh (chờ bạn duyệt thì không hết hạn). Subagent phụ (Explore, Plan…) tính là việc của PM. Agy chỉ xuất hiện khi đang làm thay Claude. Bấm vào một người để xem chi tiết.
- Trên điện thoại (artifact `https://claude.ai/artifact/WTLgH93HcDzYzCCweohosV`) thanh nút nằm dưới, trên PC tab nằm trên. Artifact chỉ thấy ảnh văn phòng mỗi lần `/office-sync` chạy; trang trên Mac thì trực tiếp từng giây.
- Bong bóng trên đầu là việc đang làm (`Read · CLAUDE.md`, `Bash · Run tests`…). Màn hình xanh = đang làm, `z` = rảnh, `!` vàng = đang chờ bạn duyệt.
- Phong bì bay giữa các bàn: bạn giao việc cho Điều phối, Điều phối giao cho subagent, subagent báo cáo lại.
- Hook chạy cho mọi phiên Claude Code trên máy. Khi server tắt, hook bỏ qua trong vòng 1 giây, không làm chậm Claude.

### Agy (Antigravity) trên Văn phòng AI

`install.py` đăng ký hook `ai-office` trong `~/.gemini/config/hooks.json`, nên Agy chạy trực tiếp (Terminal hoặc Antigravity) cũng sáng đèn ở bàn "Agy". Chỉ đăng ký `PreInvocation`, `PostToolUse`, `Stop` và luôn trả `{}`, không đụng quyền của Agy (cố ý bỏ `PreToolUse`). Chỉ gửi tên tool và tên file. Cài riêng: `python3 install.py --agy-only` (thêm `--uninstall` để gỡ).

## Agy làm tiếp khi Claude hết lượt

Khi Claude Code dừng vì hết lượt (usage limit), hook `StopFailure` chạy `office/handoff_to_agy.py`: lấy yêu cầu của bạn và những gì Claude vừa nói từ lịch sử phiên, cộng sổ bàn giao `~/.claude/handoff/<tên dự án>.md` nếu Claude có ghi, rồi chạy **agy** (Antigravity CLI) ở chế độ nền trong đúng thư mục đó. Trên Văn phòng AI sẽ thấy bàn "Agy (trợ lý)" sáng đèn.

- Agy không push, merge, đổi nhánh, xoá file hay đụng `.env`. Báo cáo và toàn bộ đầu ra nằm ở `~/.claude/handoff/<dự án>-<giờ>.log`.
- Mỗi phiên chỉ bàn giao một lần trong 30 phút. Tắt: đặt biến `AGY_HANDOFF=0`. Đổi model: `AGY_MODEL` (mặc định `gemini-4-neon-medium`).
- Khi Claude có lượt lại, bảo Claude "đọc log agy và làm tiếp" để Claude kiểm phần agy đã làm.

Riêng tư: server chỉ nghe ở `127.0.0.1`, chỉ giữ một dòng tóm tắt cho mỗi thao tác (tên file, mô tả lệnh, 60 ký tự đầu của câu bạn giao), không lưu xuống đĩa, chặn trang web khác gửi hoặc đọc sự kiện.
