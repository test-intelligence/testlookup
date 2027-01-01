module.exports = {
  // The second reporter streams every result. Its settings come from testlookup.properties, next to this file.
  reporters: ['default', 'testlookup-reporter/jest-reporter'],
}
