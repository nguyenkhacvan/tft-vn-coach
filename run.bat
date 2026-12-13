@echo off
REM TFT VN AI Coach v1.4.2 - chay nhanh tren Windows (Python 3.12; 3.13+ bi loai vi rapidocr-onnxruntime 1.4.4 cap <3.13)
REM v1.4.2: run.bat tu dong setup LLM - neu co file model tft-qwen3-0.6b-q8_0.gguf
REM trong cung thu muc thi tu tai llama-server (lan dau, ~25 MB) + khoi dong server
REM roi moi mo coach; khong co model thi coach van chay che do MetaTFT.
REM Loi that (ke ca traceback, khong chi dong timestamp) duoc ghi vao coach_error.log.
REM Round-5 post-review (P2-7, PC): cmd khong cd duoc toi duong UNC -
REM khong co guard thi user chay tu o mang chi thay loi pip/duong dan kho
REM hieu. Chan ngay tu dau, truoc ca cd.
set "_COACH_DIR=%~dp0"
if "%_COACH_DIR:~0,2%"=="\\" goto unc_err
goto local_ok
:unc_err
echo [loi] Coach khong chay duoc tu duong dan mang (UNC). Hay copy thu muc ve o dia local (vi du C:\tft-vn-coach) roi chay lai.
pause
exit /b 1
:local_ok
cd /d %~dp0
REM P1 (fix round 3, sua lai round 4/5/v1.4.2): kiem tra Python bang OUTPUT cua --version,
REM khong phai exit code. Tren PC moi chi co Microsoft Store stub: `python.exe`
REM mo Store roi exit 0, nen exit code 0 khong co nghia la co Python that.
REM Chi nhan ung vien nao in ra DUNG 2 token "Python X.Y.Z" (token 1 la
REM "Python", khong co token 3) voi X=3 va Y=12 (so sanh so, chi chu so).
REM 3.13+ BI LOAI CO Y: rapidocr-onnxruntime 1.4.4 la ban moi nhat tren PyPI
REM va Requires-Python la >=3.6,<3.13 - khong co ban nao cai duoc tren 3.13+,
REM nen pip se that bai tren 3.13+ du probe co nhan. Mo lai 3.13+ khi co ban
REM rapidocr moi ho tro no. Ca 2 dieu kien deu can:
REM   - Loi cua py launcher khi thieu ban ("Python 3.12 not found!") cung
REM     bat dau bang "Python" nen chi kiem token 1 thi VAN nhan nham -
REM     token thu 3 ("not") moi loai duoc no.
REM   - Store stub khong in gi nen khong co token nao -> bi loai.
REM Thu tu: py -3.12, roi python. Khong probe py -3.13 / py -3.14 / py -3:
REM py -3 chon ban 3.x moi nhat da cai, co the la 3.13+ (bi loai o tren).
REM Moi ung vien do ham :probe_py kiem tra (xem cuoi file).
REM Gate sys.version_info ben duoi gioi han 3.12<=v<3.13 (khu 3.13+ du probe co lo).
REM Luu y: cac dong `if` o day de rieng, khong gom trong khoi (...) - bien PY
REM gan trong ham con (call) van doc duoc binh thuong sau khi call tra ve.
set "PY="
if exist .venv\Scripts\python.exe call :probe_py ".venv\Scripts\python.exe"
if defined PY goto py_ok
call :probe_py "py -3.12"
if defined PY goto py_ok
call :probe_py "python"
if defined PY goto py_ok
echo Can Python 3.12 (rapidocr-onnxruntime 1.4.4 yeu cau ^<3.13, khong cai duoc tren 3.13+). Hay cai Python 3.12 tu python.org (tick "Add python.exe to PATH") roi chay lai.
echo [%date% %time%] python 3.12 khong chay duoc >> coach_error.log
pause
exit /b 1
:py_ok
REM P2-6: kiem tra phien ban Python 3.12 (khong chi "python chay duoc").
REM v1.4.2 fix: rapidocr-onnxruntime 1.4.4 Requires-Python <3.13, nen cap < (3, 13).
%PY% -c "import sys; sys.exit(0 if (3, 12) <= sys.version_info < (3, 13) else 1)" >nul 2>&1 || (echo Can Python 3.12 ^(dang dung ban khac; rapidocr-onnxruntime 1.4.4 khong ho tro 3.13+^). Cai Python 3.12 tu python.org roi chay lai. & echo [%date% %time%] Python khong phai 3.12 >> coach_error.log & pause & exit /b 1)
REM P2-6: gate cai thu vien bang import check, khong phai data\cache\ ton tai
REM (cache co tu lan chay truoc khong co nghia la thu vien da cai / khong hong).
%PY% -c "import requests, mss, PIL, numpy, rapidocr_onnxruntime, PySide6, keyboard" >nul 2>&1 || (
  echo [1/3] Cai thu vien ^(lan dau hoac sau khi doi Python/venv^)...
  echo Kiem tra thu vien nao thieu/hong:
  %PY% -c "import importlib.util; mods=['requests','mss','PIL','numpy','rapidocr_onnxruntime','PySide6','keyboard']; print('  Thieu/hong:', ', '.join(m for m in mods if importlib.util.find_spec(m) is None) or 'khong ro (import loi, khong phai thieu file)')"
  echo Lan dau cai khoang vai tram MB ^(PySide6 + onnxruntime^) - mang 4G yeu co the mat vai phut.
  %PY% -m pip install --retries 10 --timeout 60 -r requirements.txt 2>> coach_error.log || (echo Cai thu vien that bai. Xem coach_error.log roi kiem tra mang va chay lai. & echo [%date% %time%] pip install -r requirements.txt that bai >> coach_error.log & pause & exit /b 1)
  REM P2 (fix round 3): pip co the bao "already satisfied" + exit 0 trong khi import
  REM van loi (vd thieu VCRUNTIME140.dll) - kiem tra lai, dung o day thay vi de
  REM OCR chet tung vung sau nay.
  REM Round-5 fix (P2-3, PC): kiem tra lai phai ghi loi that vao log
  REM (2>> coach_error.log) thay vi >nul 2>&1 - neu khong, khi loi la thieu
  REM DLL thi log chi co dong timestamp, khong co chu "DLL load failed" de debug.
  %PY% -c "import requests, mss, PIL, numpy, rapidocr_onnxruntime, PySide6, keyboard" 2>> coach_error.log || (echo Thu vien van import loi sau khi cai xong - neu loi nhac VCRUNTIME140.dll / "DLL load failed", cai Microsoft Visual C++ Redistributable ban x64 roi chay lai. & echo [%date% %time%] import van loi sau pip install >> coach_error.log & pause & exit /b 1)
)
echo [2/3] Kiem tra LLM (tu khoi dong llama-server neu co model trong thu muc)...
REM v1.3.2: setup_llm.py luon tra 0 trong moi truong hop da xu ly (chua co model,
REM model loi, khong tai duoc server...) - chi khi script crash bat ngo moi co
REM exit != 0; khi do cung KHONG dung lai, coach van mo o che do MetaTFT.
%PY% setup_llm.py 2>> coach_error.log || echo [LLM] setup_llm gap su co - coach van chay che do MetaTFT (xem coach_error.log).
echo [3/3] Dong bo du lieu MetaTFT roi mo Overlay (nhan F9 trong tran de cap nhat)...
REM P1-5: chi force-refresh khi chua co cache; lan chay sau chi sync khi cache het han
REM (main.py --sync-if-stale: dung TTL 12h/24h, khong tai lai moi lan mo).
REM P1-6: --sync that bai thi dung lai, khong chay "python main.py" them lan nua.
if exist data\cache\set19_lookup_vi.json (
  %PY% main.py --sync-if-stale 2>> coach_error.log || (echo Dong bo du lieu that bai. Xem coach_error.log roi kiem tra mang va chay lai. & echo [%date% %time%] python main.py --sync-if-stale that bai >> coach_error.log & pause & exit /b 1)
) else (
  %PY% main.py --sync 2>> coach_error.log || (echo Dong bo du lieu that bai ^(khong mang / khong cache^). Kiem tra mang roi chay lai. & echo [%date% %time%] python main.py --sync that bai >> coach_error.log & pause & exit /b 1)
)
REM P1-6: chua can chinh toa do thi nhac truoc khi mo overlay voi toa do mac dinh
REM (toa do mac dinh la uoc tinh, shop co the lech ~69px).
if not exist config_regions.json (
  echo.
  echo CHUA CAN CHINH TOA DO ^(config_regions.json chua co^).
  echo Toa do mac dinh la uoc tinh chua kiem chung tren may that - shop co the doc lech.
  echo Hay chay: %PY% main.py --calibrate  trong mot tran that ^(shop hien, Borderless 1920x1080^)
  echo roi quay lai. Hoac nhan phim bat ky de mo overlay voi toa do mac dinh.
  pause >nul
)
%PY% main.py 2>> coach_error.log || (echo Loi chay Overlay ^(xem coach_error.log^). & echo [%date% %time%] python main.py that bai >> coach_error.log & pause & exit /b 1)
pause
exit /b 0

:probe_py
REM %~1 = ung vien, vd py -3.12 / python. Dat PY=%~1 neu ung vien
REM in ra dung "Python 3.<minor>" (2 token, khong token 3) voi minor chi gom
REM chu so va minor==12 (3.13+ bi loai: rapidocr-onnxruntime 1.4.4 cap
REM <3.13, xem dau file). Tra 1 neu khong dat (Store stub: khong in gi;
REM launcher thieu ban: 4 token; minor dang "12rc1": khong phai so thuan).
REM Luu y: ban RC that in "3.12.0rc1" (minor van la 12) nen VAN DUOC NHAN -
REM vo hai vi pip van cai duoc rapidocr 1.4.4 tren Python 3.12 RC (<3.13);
REM guard chi loai minor khong phai so thuan, khong phai de chan RC that.
REM Luu y: vong for /f giu dong CUOI cua output, khong phai dong dau - neu
REM --version in nhieu dong thi hanh vi khac voi ban mo phong Python trong
REM test (lay dong dau); thuc te khong co CPython nao in --version nhieu dong.
set "PYTOK="
set "PYVER="
set "PYTOK3="
set "PYMINOR="
for /f "tokens=1,2,3" %%a in ('%~1 --version 2^>^&1') do (
  set "PYTOK=%%a"
  set "PYVER=%%b"
  set "PYTOK3=%%c"
)
if not "%PYTOK%"=="Python" exit /b 1
if defined PYTOK3 exit /b 1
if not "%PYVER:~0,2%"=="3." exit /b 1
for /f "tokens=2 delims=." %%m in ("%PYVER%") do set "PYMINOR=%%m"
if "%PYMINOR%"=="" exit /b 1
REM Round-5 fix (P2-5, code): chan minor khong phai so thuan (vd "12rc1")
REM truoc khi so sanh GEQ/LEQ - neu khong, so sanh so co the hanh xu kho
REM doan tren chuoi khong phai so.
echo %PYMINOR%| findstr /R "^[0-9][0-9]*$" >nul || exit /b 1
if %PYMINOR% GEQ 12 if %PYMINOR% LEQ 12 set "PY=%~1"
exit /b 0
