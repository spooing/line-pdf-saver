# LINE PDF 자동 저장기

지정한 LINE 단톡방에 PDF가 올라오면 자동으로 PC 폴더에 저장합니다.
저장 위치: `save_dir\방이름\파일명.pdf` (같은 이름이 있으면 `파일명 (1).pdf`)

## 1. LINE 봇 만들기 (처음 한 번)

1. https://manager.line.biz 에서 **LINE 공식 계정**을 만듭니다 (무료, 이름 예: "PDF 저장봇").
2. 공식 계정 관리 화면 → **설정 → Messaging API → Messaging API 사용**을 켭니다. 프로바이더는 아무 이름으로 새로 만들면 됩니다.
3. 같은 관리 화면에서 아래 항목을 설정합니다.
   - **응답 설정**: 응답 메시지 **끄기**, 인사 메시지 **끄기**, Webhook **켜기**
     (응답 메시지를 끄지 않으면 단톡방에 자동 응답이 올라갑니다)
   - **계정 설정**: "그룹·여러 명 채팅 참여 허용"을 **켜기**
4. https://developers.line.biz/console 에서 방금 만든 채널을 엽니다.
   - **Basic settings** 탭 → `Channel secret` 복사
   - **Messaging API** 탭 → `Channel access token (long-lived)` → Issue → 복사
   - 같은 탭의 QR 코드로 봇을 **친구 추가**합니다

메뉴 이름은 LINE 쪽 업데이트에 따라 조금 다를 수 있습니다.

## 2. 프로그램 준비

```powershell
winget install --id Cloudflare.cloudflared
```

`config.example.json`을 `config.json`으로 복사한 뒤 값을 채웁니다.

| 항목 | 설명 |
|---|---|
| `channel_secret` | 1-4에서 복사한 Channel secret |
| `channel_access_token` | 1-4에서 발급한 토큰 |
| `save_dir` | PDF를 저장할 폴더 |
| `save_all_chats` | `true`면 봇이 들어가 있는 모든 방의 PDF를 저장 (기본값) |
| `allowed_chats` | `save_all_chats`가 `false`일 때만 사용. PDF를 저장할 방 ID 목록 |
| `port` | 로컬 서버 포트 (보통 그대로 두면 됨) |
| `public_url` | 비워두면 cloudflared 임시 주소를 자동으로 사용 |

## 3. 실행하고 방 등록하기

1. `run.bat`을 더블클릭합니다. "봇 연결 성공", "Webhook 연결 확인 완료"가 보이면 정상입니다.
2. LINE에서 원하는 단톡방에 봇을 초대합니다. `봇이 방에 참여했습니다: 방이름`이 나오면 끝입니다.
3. 이후 그 방에 올라오는 PDF가 자동 저장됩니다. 로그는 `line_pdf_saver.log`에도 남습니다.

봇은 방에 메시지를 보내지 않습니다. 특정 방만 저장하고 싶으면 `save_all_chats`를 `false`로 바꾸고,
`[미등록 방]` 로그에 나오는 방 ID를 `allowed_chats`에 넣으면 됩니다.

## 4. 윈도우 시작 시 자동 실행

3번까지 마치고 `run.bat`으로 PDF가 잘 저장되는 것을 확인한 다음 진행하세요.

1. `run.bat` 창을 닫습니다. 두 개가 동시에 실행되지 않게 하기 위해서입니다.
2. `autostart_on.bat`을 더블클릭합니다. 자동 실행이 등록되고 지금 바로 백그라운드에서 시작됩니다.

이후에는 로그인할 때마다 창 없이 백그라운드에서 실행됩니다.

| 하고 싶은 것 | 방법 |
|---|---|
| 잘 돌고 있는지 확인 | `line_pdf_saver.log` 열어보기 |
| 백그라운드 실행 종료 | `stop.bat` |
| 자동 실행 해제 | `autostart_off.bat` |
| 새 방 추가 | 봇을 초대한 뒤 로그 파일에서 방 ID를 찾아 `config.json`에 추가 |

- 부팅 직후 인터넷이 아직 연결되지 않았으면 연결될 때까지 기다렸다가 시작합니다.
- 절전 모드에서 깨어나거나 네트워크가 끊겨 터널이 끊어지면 자동으로 다시 연결합니다.
- `config.json` 오류처럼 설정을 고쳐야 하는 문제가 생기면 이유를 로그에 남기고 종료합니다.

## 알아둘 점

- **프로그램이 실행 중일 때만** 저장됩니다. PC가 꺼져 있는 동안 올라온 PDF는 받지 못합니다.
- 실행할 때마다 cloudflared 임시 주소가 바뀌지만, 프로그램이 LINE에 새 주소를 자동으로 등록합니다.
- 봇은 아무 말도 하지 않고 PDF만 저장합니다. 방에 있는 누구나 봇을 볼 수 있고 내보낼 수도 있습니다.
- `config.json`에는 봇 토큰이 들어 있으니 다른 사람과 공유하지 마세요.
