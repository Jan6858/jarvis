@echo off
REM Starts JARVIS on Windows: backend + frontend in two windows, then opens Chrome.
cd /d "%~dp0"
if not exist .env copy .env.example .env >nul
if not exist cert.pem call :makecert
if not exist frontend\node_modules (
  echo Installing frontend packages, one moment...
  pushd frontend & call npm install & popd
)
start "JARVIS server" cmd /k python server.py --host 127.0.0.1
start "JARVIS frontend" cmd /k "cd frontend && npm run dev"
echo Waiting for JARVIS to start...
timeout /t 8 >nul
start chrome http://localhost:5173
goto :eof

:makecert
echo Generating the local HTTPS certificate...
set "GITSSL=%ProgramFiles%\Git\usr\bin\openssl.exe"
if exist "%GITSSL%" (
  "%GITSSL%" req -x509 -newkey rsa:2048 -keyout key.pem -out cert.pem -days 365 -nodes -subj "/CN=localhost"
  goto :eof
)
python -c "import datetime as d;from cryptography import x509;from cryptography.x509.oid import NameOID;from cryptography.hazmat.primitives import hashes,serialization;from cryptography.hazmat.primitives.asymmetric import rsa;k=rsa.generate_private_key(public_exponent=65537,key_size=2048);n=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')]);now=d.datetime.now(d.timezone.utc);c=x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now).not_valid_after(now+d.timedelta(days=365)).sign(k,hashes.SHA256());open('cert.pem','wb').write(c.public_bytes(serialization.Encoding.PEM));open('key.pem','wb').write(k.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.TraditionalOpenSSL,serialization.NoEncryption()))"
goto :eof
