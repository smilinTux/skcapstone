`@smilintux/skcapstone` is published to npm again, as a thin JS bridge to the
Python CLI (`skcapstone-js`). `publish-npm` runs only for a release, after
`pypi-publish` succeeds, and sets the version from the tag; the package ships 6
files. The bridge no longer builds a shell string from its arguments.
