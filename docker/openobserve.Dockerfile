# OpenObserve distroless image + a static busybox binary for the healthcheck.
FROM alpine:3.20 AS tools
RUN apk add --no-cache busybox-static

FROM public.ecr.aws/zinclabs/openobserve:latest
COPY --from=tools /bin/busybox.static /bin/busybox
