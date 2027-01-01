import { staticFile } from "remotion";

export const FONT_FAMILY = {
  display: "'Anton', 'BebasNeue', sans-serif",
  condensed: "'BebasNeue', 'BarlowCondensed', sans-serif",
  heavy: "'ArchivoBlack', 'PoppinsExtraBold', sans-serif",
  label: "'BarlowCondensed', 'Inter', sans-serif",
  body: "'Inter', sans-serif",
  mono: "'GeistMono Nerd Font', 'JetBrainsMono Nerd Font', monospace",
};

export const fontCss = `
@font-face {
  font-family: 'Anton';
  src: url('${staticFile("fonts/Anton-Regular.ttf")}') format('truetype');
  font-weight: 400;
  font-style: normal;
  font-display: block;
}
@font-face {
  font-family: 'BebasNeue';
  src: url('${staticFile("fonts/BebasNeue-Regular.ttf")}') format('truetype');
  font-weight: 400;
  font-style: normal;
  font-display: block;
}
@font-face {
  font-family: 'ArchivoBlack';
  src: url('${staticFile("fonts/ArchivoBlack-Regular.ttf")}') format('truetype');
  font-weight: 400;
  font-style: normal;
  font-display: block;
}
@font-face {
  font-family: 'BarlowCondensed';
  src: url('${staticFile("fonts/BarlowCondensed-Bold.ttf")}') format('truetype');
  font-weight: 700;
  font-style: normal;
  font-display: block;
}
@font-face {
  font-family: 'PoppinsExtraBold';
  src: url('${staticFile("fonts/Poppins-ExtraBold.ttf")}') format('truetype');
  font-weight: 800;
  font-style: normal;
  font-display: block;
}
@font-face {
  font-family: 'Inter';
  src: url('${staticFile("fonts/Inter.ttf")}') format('truetype');
  font-weight: 100 900;
  font-style: normal;
  font-display: block;
}
`;
