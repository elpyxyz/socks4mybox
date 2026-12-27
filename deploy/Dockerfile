# The helper that applies the web UI's changes that need a restart. See compose.yaml.
FROM docker:29-cli
COPY apply-settings.sh common.sh project.sh /helper/
ENV PROJECT_FOLDER=/project
WORKDIR /project
ENTRYPOINT ["/helper/apply-settings.sh", "--watch"]
