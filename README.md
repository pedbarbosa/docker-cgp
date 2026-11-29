# cgp (PHP)

## CollectD Graph Panel (CGP) on Apache and PHP

This `php` branch holds the Dockerfile for [CollectD Graph Panel](https://github.com/pedbarbosa/CGP) running on Apache and PHP. It's published to [Docker Hub](https://hub.docker.com/r/pedbarbosa/cgp/tags) as:

| Tag | Built from |
|---|---|
| `pedbarbosa/cgp:php` | CGP's default branch |
| `pedbarbosa/cgp:php-dev` | A CGP branch, `dev` by default, to try out CGP changes before they're merged |

`pedbarbosa/cgp:latest` is the Python rewrite of CGP, on the `main` branch.

### Docker compose usage example

```
services:
  cgp:
    image: pedbarbosa/cgp:php
    container_name: cgp
    volumes:
      - /etc/localtime:/etc/localtime:ro
      - /var/lib/collectd/rrd:/var/lib/collectd/rrd:ro
    ports:
      - 80:80
    healthcheck:
      test: "curl -ILXGET http://localhost"
    restart: always
```

### Building and publishing

`./rebuild` builds `pedbarbosa/cgp:php` locally and runs `./test <image>` on it; `./rebuild dev` builds `pedbarbosa/cgp:php-dev` from CGP's `dev` branch. It doesn't publish.

The [Publish PHP image](https://github.com/pedbarbosa/docker-cgp/blob/main/.github/workflows/publish-php.yml) workflow publishes both tags. It lives on `main`, because GitHub only runs scheduled workflows from the default branch, and builds this branch:

- Daily, it publishes `php` when the published image is out of date: new commits here (other than docs and the compose example) or in CGP, a new `php:apache` base image, or Debian package updates. Run by hand, `force` publishes regardless.
- Run by hand with a CGP branch, it publishes `php-dev` from that branch.

To build the dev image without `./rebuild`, pass the branch as a build argument: `docker build --build-arg CGP_BRANCH=dev .`
