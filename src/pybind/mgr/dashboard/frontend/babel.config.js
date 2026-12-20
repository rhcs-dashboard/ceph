module.exports = function (api) {
  // The preset is only needed by babel-jest (Babel 7). Angular's tooling
  // (e.g. `ng extract-i18n`) loads Babel 8, which rejects @babel/preset-env 7.
  const isTest = api.env('test');

  const presets = isTest ? ['@babel/preset-env'] : [];
  const plugins = [];

  return {
    presets,
    plugins
  };
};
