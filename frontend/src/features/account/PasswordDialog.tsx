/* 내 비밀번호 바꾸기 (상단바의 내 이름을 누르면 열린다). 처음 받은 비밀번호를 운영 전에 바꾸는 데 쓴다. */
import { useRef } from "react";
import { api, setToken } from "@/lib/api";
import { useBusy, useToast } from "@/state/ui";

export function PasswordDialog({ close }: { close: () => void }) {
  const toast = useToast();
  const [busy, run] = useBusy();
  const cur = useRef<HTMLInputElement>(null);
  const next = useRef<HTMLInputElement>(null);
  const again = useRef<HTMLInputElement>(null);

  const ok = async () => {
    const current_password = cur.current?.value ?? "";
    const new_password = next.current?.value ?? "";
    if (!current_password) { toast("지금 비밀번호를 적어 주세요."); return; }
    if (new_password.length < 8) { toast("새 비밀번호는 8자 이상이어야 합니다."); return; }
    if (new_password !== (again.current?.value ?? "")) { toast("새 비밀번호 두 칸이 서로 다릅니다."); return; }
    const r = await run(() => api<{ access_token: string }>("POST", "/auth/password", { current_password, new_password }));
    if (!r) return;
    setToken(r.access_token); // 이전 토큰은 서버에서 더 받지 않는다
    close();
    toast("비밀번호를 바꿨습니다. 다른 기기의 로그인은 끊겼습니다.");
  };

  return (
    <>
      <h2>비밀번호 바꾸기</h2>
      <label>지금 비밀번호<input id="pw-current" type="password" autoComplete="current-password" maxLength={128} ref={cur} /></label>
      <label>새 비밀번호 (8자 이상)<input id="pw-new" type="password" autoComplete="new-password" maxLength={128} ref={next} /></label>
      <label>새 비밀번호 확인<input id="pw-again" type="password" autoComplete="new-password" maxLength={128} ref={again} /></label>
      <div className="btns">
        <button type="button" className="btn" data-act="close-dialog">취소</button>
        <button type="button" className="btn btn--main" data-act="pw-ok" disabled={busy} onClick={ok}>바꾸기</button>
      </div>
    </>
  );
}
