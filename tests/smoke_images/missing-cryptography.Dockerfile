# The slim image without `cryptography`. The audit owner imports neither it nor PyYAML, so the
# image's default command still starts. Only the approval service fails.
ARG BASE
FROM ${BASE}
RUN pip uninstall --yes cryptography
