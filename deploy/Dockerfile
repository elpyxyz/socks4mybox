# The helper that applies the web UI's domain and memory limit. See compose.yaml.
FROM docker:29-cli
COPY apply-settings.sh common.sh /helper/
ENV PROJECT_FOLDER=/project
WORKDIR /project
ENTRYPOINT ["/helper/apply-settings.sh", "--watch"]
