# odrive_gui

Install the server dependencies with
`python -m pip install flask flask_socketio flask_cors odrive-eha`.
The server uses the private Fibre client supplied by `odrive-eha`.
For a local build, follow the [MINI tools instructions](../tools/README.md).

## Development and testing instructions

### Project setup
```
npm install
```

### Compiles and hot-reloads for development
```
npm run serve
```

### Lints and fixes files
```
npm run lint
```

### Serve electron version of GUI
```
npm run electron:serve
```

### Package electron app into executable
```
npm run electron:build
```

### Build electron app for all platforms
```
npm run electron:build -- -mwl
```

### Running from source
On the devel git branch, there may be unreleased changes to dependencies like fibre or the ODrive enumerations.
Use this command to launch the GUI with the dependencies from the repo:
```
npm run electron:serve -- ../tools/
```

### Building for rpi and potentially other ARM platform devices

PhantomJS is required as a dependency, so it must be installed first:
```
sudo apt install phantomjs
```

After it is installed, `npm run electron:build` can be used to build the AppImage for ARM

### Customize configuration
See [Configuration Reference](https://cli.vuejs.org/config/).
