# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTIBILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
# General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.


import bpy
import blf
import math
import mathutils
import bmesh
import bpy_extras
import collections
import time
import copy
import os
import gc
from .utils.pqutil import *
from .utils import draw_util
from .utils.dpi import *
from .pq_icon import *
from .subtools import *
from .QMesh import *
from .gizmo_preselect import PQ_GizmoGroup_Base            
import bpy.utils.previews

from _bpy import types as bpy_types
StructRNA = bpy_types.bpy_struct

__all__ = ['MESH_OT_poly_quilt', 'MESH_OT_poly_quilt_retopo' , 'MESH_OT_poly_quilt_daemon' ]

if not __package__:
    __package__ = "poly_quilt"

def enum_geometry_type_callback(scene, context):
    items=(('VERT', "Vertex", "" , custom_icon("icon_geom_vert") , 1),
            ('EDGE', "Edge", "", custom_icon("icon_geom_edge") , 2),
            ('TRI' , "Triangle", "", custom_icon("icon_geom_triangle") , 3 ),
            ('QUAD', "Quad" , "", custom_icon("icon_geom_quad") , 0),
            ('POLY', "Polygon", "", custom_icon("icon_geom_polygon") , 4))
    return items

def enum_move_type_callback(scene, context):
    items=(('FREE', "Free", "" , custom_icon("icon_move_free") , 0),
            ('X', "X", "" , custom_icon("icon_move_x") , 1),
            ('Y' , "Y", ""  , custom_icon("icon_move_y") , 2),
            ('Z', "Z", "" , custom_icon("icon_move_z") , 3),
            ('NORMAL', "Normal", "" , custom_icon("icon_move_normal") , 4) ,
            ('TANGENT', "Tangent", "" , custom_icon("icon_move_tangent") , 5)
        )
    return items

def enum_brush_type_callback(scene, context):
        items=(('SMOOTH' , "Smooth", "" , custom_icon("icon_brush_relax") , 0),
               ('MOVE' , "Move", "" , custom_icon("icon_brush_move") , 1 ) ,
               ('DELETE' , "Delete", "" , custom_icon("icon_brush_delete") , 2 ) ,
               ('PIN' , "Pin", "Paint the vertex_pinned group (Smooth ignores pinned vertices)" , 'PINNED' , 3 ) ,
               ('UNPIN' , "Unpin", "Erase weight from the vertex_pinned group" , 'UNPINNED' , 4 ) )
        return items

def enum_override_brush_type_callback(scene, context):
        items=(('NONE' , "None", "" , 'DOT' , 0),
               ('SMOOTH' , "Smooth", "" , custom_icon("icon_brush_relax") , 1),
               ('MOVE' , "Move", "" , custom_icon("icon_brush_move") , 2 ) ,
               ('DELETE' , "Delete", "" , custom_icon("icon_brush_delete") , 3 ) )
        return items

class MESH_OT_poly_quilt_base(bpy.types.Operator):
    """Draw Polygons with the mouse"""
    bl_idname = "mesh.poly_quilt"
    bl_label = "PolyQuilt"
    bl_options = {'REGISTER' , 'UNDO'}
    __draw_handle2D = None
    __draw_handle3D = None
    __timer_handle = None
    __pre_timr = 0
    __cur_timr = 0

    tool_mode : bpy.props.EnumProperty(
        name="Tool Mode",
        description="Tool Mode",
        options = {'HIDDEN'} ,
        items=enum_tool_callback,
    )

    geometry_type : bpy.props.EnumProperty(
        name="Geometry Type",
        description="Geometry Type.",
        options = {'HIDDEN'} ,
        items=enum_geometry_type_callback 
    )

    plane_pivot : bpy.props.EnumProperty(
        name="Plane Pivot",
        description="Plane Pivot",
        options = {'HIDDEN'} ,
        items=[('OBJ' , "Object Center", "" , "PIVOT_MEDIAN" , 0),
               ('3D' , "3D Cursor", "" , "PIVOT_CURSOR" , 1 ) ],
        default='OBJ',
    )

    move_type : bpy.props.EnumProperty(
        name="Move Type",
        description="Move Type.",
        options = {'HIDDEN'} ,
        items=enum_move_type_callback,
    )

    snap_mode : bpy.props.EnumProperty(
        name="Snap Mode",
        description="Snap Mode",
        options = {'HIDDEN'} ,
        items=[('ON' , "On", "" ),
               ('OFF' , "Off", "" ) ,
               ('AUTO' , "Auto", "" ) ],
        default='ON',
    )

    loopcut_mode : bpy.props.EnumProperty(
        name="LoopCut Mode",
        description="LoopCut Mode",
        options = {'HIDDEN'} ,
        items=[('EQUAL' , "Equal", "" ),
               ('EVEN' , "Even", "" ) ],
        default='EQUAL',
    )

    extrude_mode : bpy.props.EnumProperty(
        name="Extrude Mode",
        description="Extrude Mode",
        options = {'HIDDEN'} ,
        items=[('PARALLEL' , "Parallel", "" ),
               ('BEND' , "Bend", "" ) ,
               ('FLEXIBLE' , "Flex", "" ) ],
        default='PARALLEL',
    )


    brush_type : bpy.props.EnumProperty(
        name="Brush Type",
        description="Brush Type.",
        options = {'HIDDEN'} ,
        items=enum_brush_type_callback,
    )

#    brush_override : bpy.props.EnumProperty(
#        name="Override Brush Type",
#        description="Override Brush Type.",
#        items=enum_override_brush_type_callback,
#    )
    

    def __del__(self):
        MESH_OT_poly_quilt.handle_remove()

    def execute(self, context):
        if hasattr( self , 'redo_info' ) and self.redo_info :
            return {self.redo_info[0]( context )}
        return {'CANCELLED'}

    def draw_prop(self, context):
        if hasattr( self , 'redo_info' ) and self.redo_info :
            layout = self.layout
            col = layout.column()
            properties = StructRNA.path_resolve(self, "properties")
            l_rna = getattr(properties, "bl_rna", None)
            for prop in self.redo_info[1] : 
                if prop in l_rna.properties.keys() :
                    col.prop(self.properties, prop , expand  = True)

    def modal(self, context, event):
        def Exit() :
            MESH_OT_poly_quilt.handle_remove()
            self.RemoveTimerEvent(context)
            self.bmo = None
            PQ_GizmoGroup_Base.running_polyquilt = False

        if context.region == None :
            self.report({'WARNING'}, "Oops!context.region is None!Cancel operation:(" )
            Exit()
            return {'CANCELLED'}            

        if self.bmo.CheckValid(context) == False :
            self.report({'WARNING'}, "Oops!Data black was broken! Cancel operation:(" )
            Exit()
            return {'CANCELLED'}            

        try :
            val = self.update( context, event)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.bmo.invalid = True
            Exit()
            self.report({'ERROR'}, "PolyQuilt: %s (see the console)" % e )
            return {'CANCELLED'}

        if 'CANCELLED' in val or 'FINISHED' in val or 'RUNNING_MODAL' not in val and 'PASS_THROUGH' not in val :
            Exit()
        return val

    def update(self, context, event):
        if self.preferences.is_debug :
            t = time.time()

        if event.type == 'TIMER':
            if self.currentSubTool is None or not self.currentSubTool.check_animated(context) :
                return {'PASS_THROUGH'}

        context.area.tag_redraw()

        MESH_OT_poly_quilt.handle_remove()

        if self.bmo.obj != context.active_object or self.bmo.bm.is_valid is False :            
            self.report({'WARNING'}, "BMesh Broken..." )
            return {'CANCELLED'}

        self.bmo.CheckValid( context )
        ret = 'FINISHED'

        self.mouse_pos = mathutils.Vector((event.mouse_region_x, event.mouse_region_y))                

        if event.type == 'ESC' or event.type == 'RET':
            if self.currentSubTool is not None :
                self.currentSubTool.OnExit()     
                self.currentSubTool = None 
    
        if self.currentSubTool is not None :
            ret = self.currentSubTool.Update(context, event)
            context.window.cursor_set( self.currentSubTool.CurrentCursor() )
            if hasattr( self , "report_message" ) :
                self.report({self.report_message[0]}, self.report_message[1] )

        if self.preferences.is_debug :
            self.count = self.count + 1
            self.time = time.time() - t
            if self.maxTime < self.time :
                self.maxTime = self.time
            self.debugStr = "eventValue = " + str(event.value) + " type = "+ str(event.type) + " - " + str(self.count) + " time = " + str(self.time) + " max = " + str(self.maxTime)

        if ret == 'FINISHED' or ret == 'CANCELLED' :
            pass
        else :
            MESH_OT_poly_quilt.handle_add(self,context)

        return {ret}

    def invoke(self, context, event):
        MESH_OT_poly_quilt.__pre_timr = MESH_OT_poly_quilt.__cur_timr
        MESH_OT_poly_quilt.__cur_timr = time.time()

        self.preferences = context.preferences.addons[__package__].preferences
        if context.region == None :
            self.report({'WARNING'}, "Oops!context.region is None!Cancel operation:(" )
            return {'CANCELLED'}            

        tool_mode = self.tool_mode
        if self.tool_mode == 'NONE' :
            return {'PASS_THROUGH'}

        if context.area.type == 'VIEW_3D' and context.mode == 'EDIT_MESH' :
            self.preselect = PQ_GizmoGroup_Base.get_gizmo( context.region_data )
            if self.preselect is not None and self.preselect.bmo is None :
                # the cached mesh wrapper was dropped (undo, redo, gizmo error): rebuild it, do not switch tool
                self.preselect.bmo = QMesh( context.active_object , self.preferences )
            if self.preselect == None or self.preselect.bmo  == None :  
                bpy.ops.wm.tool_set_by_id(name="mesh_tool.poly_quilt") # hack if error, restarting tool, ussaly when tool is runnig and switching workspace
                try:
                    if self.preselect.currentElement == None : # most common error, skip for user
                        pass
                    self.report({'WARNING'}, "PolyQuilt Tool Error" )
                except:
                    return {'CANCELLED'}            

            if self.preselect.currentElement == None :
                return {'CANCELLED'} 


            if context.space_data.show_gizmo is False :
                self.report({'WARNING'}, "Gizmo is not active.Please check Show Gizmo and try again" )
                return {'CANCELLED'}

            if not self.preselect.currentElement.is_valid :
                self.report({'WARNING'}, "Element data is invalid!" )
                return {'CANCELLED'}

            element = self.preselect.currentElement
            self.currentTarget = element

            if element == None or ( element.isEmpty == False and element.is_valid == False ) :
                self.report({'WARNING'}, "Invalid Data..." )
                return {'CANCELLED'}

            self.bmo = self.preselect.bmo
            if self.bmo.obj != context.active_object or self.bmo.bm.is_valid is False :            
                self.report({'WARNING'}, "BMesh Broken..." )
                return {'CANCELLED'}
            if not maintools[self.tool_mode].Check( None , element ) :
                return {'CANCELLED'}
            self.mouse_pos = mathutils.Vector((event.mouse_region_x, event.mouse_region_y))      
            self.start_mouse_pos = self.mouse_pos          
            self.currentSubTool = maintools[self.tool_mode](self , element, event.type )
            self.currentSubTool.OnInit(context )
#            self.currentSubTool.Update(context, event)

            if self.preferences.is_debug :
                self.debugStr = "invoke"
                self.count = 0
                self.time = 0
                self.maxTime = 0

            bpy.context.window.cursor_set( self.currentSubTool.CurrentCursor() )
            context.window_manager.modal_handler_add(self)
#           MESH_OT_poly_quilt.handle_add(self,context)
            self.AddTimerEvent(context)
            PQ_GizmoGroup_Base.running_polyquilt = True
            QSnap.update(context)
            
            result = { self.currentSubTool.Update(context, event) }
            if 'FINISHED' in result or 'CANCELLED' in result :
                # the modal handler will never run, so nobody else would reset the flag
                MESH_OT_poly_quilt.handle_remove()
                self.RemoveTimerEvent(context)
                PQ_GizmoGroup_Base.running_polyquilt = False
            return result
        else:
            self.report({'WARNING'}, "View3D not found, cannot run operator" + event.type + "|" + event.value )
            return {'CANCELLED'}

    def cancel( self , context):
        MESH_OT_poly_quilt.handle_remove()
        self.RemoveTimerEvent(context)
        PQ_GizmoGroup_Base.running_polyquilt = False
#       gc.collect()

    @staticmethod
    def can_draw(self , context) :
        """Draw callbacks can fire after undo / mode switch / object deletion, when the stored
        object or bmesh no longer exist; touching them there crashes Blender, so check first."""
        try :
            if self is None or context.mode != 'EDIT_MESH' :
                return False
            bmo = getattr( self , "bmo" , None )
            if bmo is None or not bmo.bm.is_valid :
                return False
            obj = context.active_object
            if obj is None or bmo.obj != obj or obj.name not in bpy.data.objects :
                return False
            return True
        except ( ReferenceError , AttributeError , ValueError ) :
            return False

    @staticmethod
    def draw_callback_px(self , context , region_data):
        if not MESH_OT_poly_quilt.can_draw( self , context ) :
            return
        if self != None and context.region_data == region_data :
            if self.preferences.is_debug :
                font_id = 0  # XXX, need to find out how best to get this.
                # draw some text
                blf.position(font_id, 15, 40, 0)
                blf.size(font_id, 20, 72)
                blf.draw(font_id, ">>" + self.debugStr )
                if self.currentSubTool is not None :
                    blf.position(font_id, 15, 20, 0)
                    blf.size(font_id, 20, 72)
                    blf.draw(font_id, self.currentSubTool.Active().name +" > " + self.currentSubTool.Active().debugStr )

            if self.currentSubTool is not None :
                self.currentSubTool.Draw2D(context)

    @staticmethod
    def draw_callback_3d(self , context , region_data):
        if not MESH_OT_poly_quilt.can_draw( self , context ) :
            return
        if self.currentSubTool is not None :
            try :
                self.currentSubTool.Draw3D(context)
            except ( ReferenceError , ValueError ) :
                pass

    @staticmethod
    def handle_reset(self,context):
        MESH_OT_poly_quilt.handle_remove()
        MESH_OT_poly_quilt.handle_add(self,context)    

    @staticmethod
    def handle_add(self,context):
        args = (self, context , context.region_data)        
        MESH_OT_poly_quilt.__draw_handle2D = bpy.types.SpaceView3D.draw_handler_add( MESH_OT_poly_quilt.draw_callback_px, args, 'WINDOW', 'POST_PIXEL')
        MESH_OT_poly_quilt.__draw_handle3D = bpy.types.SpaceView3D.draw_handler_add( MESH_OT_poly_quilt.draw_callback_3d, args, 'WINDOW', 'POST_VIEW')

    @staticmethod
    def handle_remove():
        if MESH_OT_poly_quilt.__draw_handle3D is not None:
            bpy.types.SpaceView3D.draw_handler_remove( MESH_OT_poly_quilt.__draw_handle3D, 'WINDOW')
            MESH_OT_poly_quilt.__draw_handle3D = None

        if MESH_OT_poly_quilt.__draw_handle2D is not None:
            bpy.types.SpaceView3D.draw_handler_remove( MESH_OT_poly_quilt.__draw_handle2D, 'WINDOW')
            MESH_OT_poly_quilt.__draw_handle2D = None            

    @classmethod
    def AddTimerEvent( cls , context , time = 1.0 / 30.0 ) :
        if cls.__timer_handle is None :
            cls.__timer_handle = context.window_manager.event_timer_add( time , window = context.window)

    @classmethod
    def RemoveTimerEvent( cls , context ) :
        if cls.__timer_handle is not None:
            context.window_manager.event_timer_remove(cls.__timer_handle)
            cls.__timer_handle = None

    @property
    def is_snap( self ) :
        if self.snap_mode == 'ON' :
            return True
        if self.snap_mode == 'OFF' :
            return False
        return bpy.context.scene.tool_settings.use_snap

class MESH_OT_poly_quilt(MESH_OT_poly_quilt_base):
    """Draw Polygons with the mouse"""
    bl_idname = "mesh.poly_quilt"
    bl_label = "PolyQuilt"
class MESH_OT_poly_quilt_retopo(MESH_OT_poly_quilt_base):
    """Retopology with the mouse"""
    bl_idname = "mesh.poly_quilt_retopo"
    bl_label = "PolyQuilt::Retopo"

    edge_divide : bpy.props.IntProperty(
        name="Edge Divide",
        description="Edge Divide",
        default=0,
        min=0,
        max=64)

    edge_slide : bpy.props.IntProperty(
        name="Edge Slide",
        description="Edge Slide",
        default=0,
        min=0,
        max=64)

    edge_offset : bpy.props.FloatProperty(
        name="Edge Offset",
        description="Edge Offset",
        default=0,
        min=-100,
        max=100)

    def draw(self, context):
        self.draw_prop(context)

class MESH_OT_poly_quilt_daemon(bpy.types.Operator):
    """Check Modifire"""
    bl_idname = "none.poly_quilt_daemon"
    bl_label = "PolyQuiltDaemon"

    is_running = False
    is_scene_update = False

    @classmethod
    def poll( cls , context ) :
        return not MESH_OT_poly_quilt_daemon.is_running

    def modal(self, context, event):
        if event.type == 'TIMER' :
            return {'PASS_THROUGH'}

        # 自分を使っているツールを探す。
        if context.mode != 'EDIT_MESH' or not any( [ "mesh_tool.poly_quilt" in tool.idname for tool in context.workspace.tools ] ) :
            MESH_OT_poly_quilt_daemon.shutdown()
            context.window.cursor_set( 'DEFAULT' )
            return {'CANCELLED'}

        if PQ_GizmoGroup_Base.recive_event( context, event ) :
            context.area.tag_redraw()
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}

    @staticmethod
    def shutdown() :
        """Idempotent teardown, also used when Blender removes the modal handler itself (file load, undo)."""
        if not MESH_OT_poly_quilt_daemon.is_running :
            return
        MESH_OT_poly_quilt_daemon.is_running = False
        QSnap.remove_ref()
        for handlers , func in ( ( bpy.app.handlers.depsgraph_update_post , MESH_OT_poly_quilt_daemon.depsgraph_update_post_handler ) ,
                                 ( bpy.app.handlers.depsgraph_update_pre , MESH_OT_poly_quilt_daemon.depsgraph_update_pre_handler ) ) :
            while func in handlers :
                handlers.remove( func )

    def cancel(self, context):
        MESH_OT_poly_quilt_daemon.shutdown()

    def invoke(self, context, event):
        if MESH_OT_poly_quilt_daemon.is_running :
            return {'CANCELLED'}
        QSnap.add_ref( context )
        MESH_OT_poly_quilt_daemon.is_running = True
        context.window_manager.modal_handler_add(self)
        bpy.app.handlers.depsgraph_update_post.append( MESH_OT_poly_quilt_daemon.depsgraph_update_post_handler )
        bpy.app.handlers.depsgraph_update_pre.append( MESH_OT_poly_quilt_daemon.depsgraph_update_pre_handler )
        return {'RUNNING_MODAL'}

    @staticmethod
    def depsgraph_update_post_handler( scene):
        PQ_GizmoGroup_Base.depsgraph_update_post( scene )

    @staticmethod
    def depsgraph_update_pre_handler( scene):
        PQ_GizmoGroup_Base.depsgraph_update_post( scene )
