# Extra CA certificates for Docker builds

Leave this folder empty on normal networks.

On a corporate network that inspects HTTPS, `docker build` fails with
`CERTIFICATE_VERIFY_FAILED`. Put your company's root certificate here as a
PEM file ending in `.crt` (ask IT, or export it from Windows: `certmgr.msc` →
Trusted Root Certification Authorities → your company's root → Export →
"Base-64 encoded X.509"). The Dockerfile installs every `.crt` in this folder.