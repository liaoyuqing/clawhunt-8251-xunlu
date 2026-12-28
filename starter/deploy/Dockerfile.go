ARG PROFILE=v332
FROM golang:1.24-alpine AS build
ARG PROFILE
ARG COMPONENT=api
WORKDIR /src
COPY ${PROFILE}/ /src/
RUN CGO_ENABLED=0 GOFLAGS=-mod=vendor go build -trimpath -o /out/xunlu ./cmd/${COMPONENT}
FROM alpine:3.20
RUN adduser -D -u 10001 xunlu
COPY --from=build /out/xunlu /usr/local/bin/xunlu
USER xunlu
ENTRYPOINT ["/usr/local/bin/xunlu"]
