ARG PROFILE=v332
FROM golang:1.24-alpine AS build
ARG PROFILE
ARG COMPONENT=api
WORKDIR /src
COPY ${PROFILE}/ /src/
RUN CGO_ENABLED=0 GOFLAGS=-mod=vendor go build -trimpath -o /out/xunlu ./cmd/${COMPONENT} && if [ "${COMPONENT}" = "api" ] && [ -d ./cmd/migrate ]; then CGO_ENABLED=0 GOFLAGS=-mod=vendor go build -trimpath -o /out/xunlu-migrate ./cmd/migrate; fi
FROM alpine:3.20
ARG COMPONENT=api
ENV COMPONENT=${COMPONENT}
RUN adduser -D -u 10001 xunlu
COPY --from=build /out/ /usr/local/bin/
USER xunlu
ENTRYPOINT ["/bin/sh", "-c", "if [ \"$COMPONENT\" = \"api\" ] && [ -x /usr/local/bin/xunlu-migrate ]; then /usr/local/bin/xunlu-migrate && exec /usr/local/bin/xunlu; else exec /usr/local/bin/xunlu; fi"]
