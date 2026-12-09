# 어민 앱 데이터 서버

양식장 주변의 날씨·바다·수질 데이터를 모아서, 앱이 바로 쓸 수 있는 스냅샷 하나로 만드는 코드예요.
한 시간마다 Firebase에서 자동으로 돌고, 결과는 Firestore `snapshots/{지점}` 문서에 저장돼요.

## 지금 되는 것 / 안 되는 것

| 항목 | 출처 | 상태 |
|---|---|---|
| 기온, 풍속·풍향, 최근 3일 비, 시간별 바람 | Open-Meteo | 키 없이 동작 |
| 파고, 수온 2주(모델 예측) | Open-Meteo marine | 키 없이 동작 |
| 붉은갯병·출항 위험 판단 | 위 값 + `config.RULES` | 동작 |
| 기상청 단기예보(기온·바람·비·파고) | 공공데이터포털 | 키 넣으면 동작 |
| 기상특보 | 공공데이터포털 | 키 넣으면 동작 (응답 항목 이름은 명세서로 한 번 확인) |
| 만조·간조 (목포 DT_0007) | 국립해양조사원 조석예보(고·저조) | 키 넣으면 동작 |
| 염분, 질산질소, 총질소, 총인, COD | 해수부 실시간 해양수질자동측정망 센서자료 | 키 + 영산목포 정점코드 필요 |

수질 센서자료 API 하나에 염분과 영양염이 다 들어 있어서, '관측소 측정자료정보' API는 지금 코드에선 안 써요.

## 1. 내 컴퓨터에서 먼저 실행해 보기

```bash
cd functions
pip install requests
python run_local.py
```

화면에 스냅샷(JSON)이 나오면 성공이에요. 키가 없으면 기상청·조석·수질은 건너뛰고 `errors`에 이유가 적혀요.

## 2. 공공데이터포털 키 넣기

1. data.go.kr에서 아래 API를 활용신청해요.
   - 기상청_단기예보 조회서비스
   - 기상청_기상특보 조회서비스
   - 국립해양조사원 조석예보(고·저조)
   - 해양수산부_실시간 해양수질자동측정망 관측정보 센서자료 정보 (염분·영양염)
   - 해양수산부_실시간 해양수질자동측정망 관측소 측정자료정보 (예비용)
2. 마이페이지에서 **Decoding 키**를 복사해요. (신청 직후 1~2시간은 안 될 수 있어요)
3. 키는 코드에 쓰지 말고 환경변수로 넣어요.
   - Windows PowerShell: `$env:DATA_GO_KR_KEY="키"`
   - Mac/Linux: `export DATA_GO_KR_KEY="키"`
4. 다시 `python run_local.py`를 실행해서 `weather.kma`와 `warnings`가 채워지는지 봐요.

## 3. 영산목포 정점코드 찾기

```bash
python find_station.py
```

모든 수질 정점의 최근 값이 나와요. 해양환경정보포털(meis.go.kr) 수질자동측정망의 영산목포 수온·질산질소와
같은 값인 줄을 찾아서, 그 줄의 코드를 `functions/collector/config.py`의 `wq_sensor_station`에 넣으면 돼요.
양식장 좌표(`lat`, `lon`)도 실제 위치로 바꿔 주세요.

## 4. Firebase에 올리기

1. Firebase 프로젝트를 만들고 Firestore를 켜요. 정해진 시간마다 도는 함수는 **Blaze 요금제**가 필요해요(무료 사용량 안에서는 대부분 0원).
2. Firebase CLI 설치 후 이 폴더에서:
   ```bash
   firebase init functions        # Python 선택, 기존 functions 폴더 사용
   firebase functions:secrets:set DATA_GO_KR_KEY
   firebase deploy --only functions
   ```
3. Firestore에 `snapshots/songgong` 문서가 한 시간마다 갱신되면 끝이에요.

## 위험 판단 기준 바꾸기

`functions/collector/config.py`의 `RULES`만 고치면 돼요. 지금 값은 임시값이라
수산기술센터나 실제 양식하시는 분들 의견을 듣고 조정하는 걸 추천해요.
