# Local FileX integration

These tarballs are built from the local xfile checkout, including the folder
console and the React config declaration fix. They have not been published.
The source manifests retain version 0.60.0; these files are local snapshots,
not a downgrade to registry artifacts. package.json and package-lock.json use
relative file dependencies and overrides for all four packages.

After editing xfile, run `pnpm run build:packages` there, then run
`pnpm pack --pack-destination <this directory>` from packages/app-ui,
packages/core, packages/webcomponent and packages/react. Reinstall all four
file dependencies and refresh the lockfile integrity after replacing tarballs.
Do not run publish or release. Keep this directory with the consuming project
so local installation does not depend on an absolute developer-machine path.

Run `npm run test:filex-local` from frontend/ for the synthetic browser tests.
They launch the local SaaS dev server on 127.0.0.1:3017 and use installed Chrome;
all API responses use synthetic fixtures, with no production credentials/data.
The source workspace has `pnpm --filter @brftech/filex-react test:types` to
check the built declaration contract after building the packages.
