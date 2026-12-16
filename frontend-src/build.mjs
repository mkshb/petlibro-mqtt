// Builds the cards into the integration's frontend folder: one file per
// card, shared code bundled in, not minified, so the shipped file stays
// readable. Run `npm run build` after changing anything in src/.
import { build } from "esbuild";

const OUT = "../custom_components/petlibro_mqtt/frontend";
const CARDS = [
  "petlibro-mqtt-luma-card",
  "petlibro-mqtt-visits-card",
  "petlibro-mqtt-pet-card",
  "petlibro-mqtt-fountain-card",
];

for (const card of CARDS) {
  await build({
    entryPoints: [`src/${card}.ts`],
    outfile: `${OUT}/${card}.js`,
    bundle: true,
    format: "esm",
    target: "es2022",
    charset: "utf8",
    legalComments: "none",
    banner: {
      js: `/* PETLIBRO MQTT (local): ${card}. Built from frontend-src/src/${card}.ts,\n * do not edit here: change the source and run \`npm run build\` in frontend-src/. */`,
    },
    logLevel: "warning",
  });
}
