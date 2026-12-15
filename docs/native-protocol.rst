.. _native-protocol:

================================================================================
Native Protocol
================================================================================

This protocol is what the :code:`odrivetool-eha` uses to talk to the ODrive.
If you have a choice, this is the recommended protocol for all applications. 
The native protocol runs on :ref:`USB <usb-doc>` and on :ref:`UART <uart-doc>`.

Python
--------------------------------------------------------------------------------

The :code:`odrivetool-eha` you installed as part of the :ref:`Getting Started guide <install-odrivetool>` comes with a library that you can use to easily control the ODrive from Python.

Assuming you already installed the odrive library (:code:`pip install odrive-eha`), the simplest program to control the ODrive is this:

.. code:: Python

    import odrive_eha
    odrv0 = odrive_eha.find_any()
    print(str(odrv0.vbus_voltage))


For a more comprehensive example, see `tools/odrive_demo.py <https://github.com/ssXue/mks-odrive-mini-firmware/blob/main/tools/odrive_demo.py>`_.

Other Languages
--------------------------------------------------------------------------------

We don't have an official library for you just yet. Check the community, there might be someone working on it. 
If you want to write a library yourself, refer to the :ref:`native protocol specification <protocol-doc>`. 
You are of course welcome to contribute it back.